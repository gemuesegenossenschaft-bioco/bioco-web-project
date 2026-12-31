"""The disposable WordPress of wordpress_docs_site.py on two real hostnames (#358).

Each name has its own document root and PHP server, like two sites of the hosting. The one of
docs.bioco.test holds a copy of wordpress/deploy/docs-host and nothing else. TLS ends in a
small proxy with its own certificate, so that Secure cookies behave as in production. The
proxy chooses the server by the name in the TLS handshake, as a web server does.
Needs the openssl command beside the requirements of wordpress_docs_site.py.
"""
import html
import http.client
import http.cookiejar
import os
import re
import select
import shutil
import signal
import socket
import ssl
import subprocess
import threading
import time
from urllib.parse import urlsplit
from urllib.request import HTTPCookieProcessor, HTTPSHandler, build_opener

import wordpress_docs_site
from wordpress_docs_site import WORDPRESS, Client, NoRedirect, Site, unavailable

MAIN, DOCS = 'bioco.test', 'docs.bioco.test'
SESSION, STATE = '__Host-bioco-docs', '__Host-bioco-docs-login-'


class LocalConnection(http.client.HTTPSConnection):
    """Both names lead to this machine without a change to its hosts file."""

    def connect(self):
        sock = socket.create_connection(('127.0.0.1', self.port), self.timeout)
        self.sock = ssl._create_unverified_context().wrap_socket(sock, server_hostname=self.host)


class LocalHandler(HTTPSHandler):
    def https_open(self, request):
        return self.do_open(LocalConnection, request)


class Browser(Client):
    """Cookies like a browser: without a Domain attribute they stay on their own host."""

    def __init__(self, site):
        super().__init__(site.base)
        self.site = site
        self.jar = http.cookiejar.CookieJar(http.cookiejar.DefaultCookiePolicy(
            strict_ns_domain=http.cookiejar.DefaultCookiePolicy.DomainStrict))
        self.opener = build_opener(HTTPCookieProcessor(self.jar), LocalHandler(), NoRedirect)

    def cookie(self, name):
        return next((cookie for cookie in self.jar if cookie.name == name), None)

    def docs(self, path='/', **headers):
        return self.get(self.site.docs + path, **headers)

    def states(self):
        """Cookies of the logins that have begun, as name=value."""
        return [f'{cookie.name}={cookie.value}' for cookie in self.jar if cookie.name.startswith(STATE)]

    def follow(self, response, limit=8):
        """Follow redirects and the form with the code. Returns the answer and all addresses on the way."""
        way = []
        while response.location or handover(response):
            assert len(way) < limit, way
            if form := handover(response):
                way.append(form[0])
                response = self.request('POST', form[0], form[1])
            else:
                way.append(response.location)
                response = self.get(response.location)
        return response, way

    def code(self, path='/'):
        """Go from the documentation to the point where the browser would hand in the code."""
        ask = self.docs(path)
        assert ask.status == 302 and urlsplit(ask.location).netloc == urlsplit(self.site.base).netloc, ask.text
        issued = self.get(ask.location)
        assert handover(issued), (issued.status, issued.location, issued.text)
        return handover(issued)[1]['code']

    def redeem(self, code, **headers):
        return self.request('POST', self.site.docs + '/konto/anmelden/', {'code': code}, headers)

    def open_docs(self, path='/'):
        response, _ = self.follow(self.docs(path))
        assert response.status == 200 and self.cookie(SESSION), response.text
        return response

    def log_out_of_docs(self):
        page = self.docs('/').text
        token = re.search(r'name="token" value="([a-f0-9]{64})"', page)[1]
        return self.request('POST', self.site.docs + '/konto/abmelden/', {'token': token})


def handover(response):
    """Address and fields of the form that hands the code to the documentation, or None."""
    form = re.search(r'<form id="uebergabe" method="post" action="([^"]+)">(.*?)</form>', response.text, re.S)
    return form and (html.unescape(form[1]), dict(re.findall(r'type="hidden" name="(\w+)" value="(\w+)"', form[2])))


class TwoHosts(Site):
    def __init__(self, directory, **constants):
        if not shutil.which('openssl'):
            unavailable('The openssl command is required')
        super().__init__(directory)
        self.entry = self.root.parent / 'docs-host'
        shutil.copytree(WORDPRESS / 'deploy/docs-host', self.entry)
        self.config = self.root.parent / 'bioco-docs-wordpress.txt'
        self.docs_port, self.docs_process = free_port(), None
        self.proxy = TLSProxy(self.root.parent, {MAIN: self.port, DOCS: self.docs_port})
        self.base = f'https://{MAIN}:{self.proxy.port}'
        self.docs = f'https://{DOCS}:{self.proxy.port}'
        # What a web server with TLS tells PHP.
        tls = f"<?php if (str_ends_with($_SERVER['HTTP_HOST'] ?? '', ':{self.proxy.port}')) $_SERVER['HTTPS'] = 'on'; "
        # The log of a web server: address and referrer.
        tls += (f"file_put_contents('{self.root.parent}/access.log', $_SERVER['REQUEST_METHOD'] . ' ' . $_SERVER['HTTP_HOST'] . $_SERVER['REQUEST_URI']"
                " . ' ' . ($_SERVER['HTTP_REFERER'] ?? '') . PHP_EOL, FILE_APPEND);")
        router = self.root / 'router.php'
        router.write_text(router.read_text().replace('<?php', tls, 1))
        # Stands for the .htaccess of that directory.
        docs_router = self.root.parent / 'docs-router.php'
        docs_router.write_text(f"{tls} $_SERVER['SCRIPT_NAME'] = $_SERVER['PHP_SELF'] = '/index.php'; "
                               f"$_SERVER['SCRIPT_FILENAME'] = '{self.entry}/index.php'; require '{self.entry}/index.php';")
        self.docs_process = subprocess.Popen(
            [*getattr(wordpress_docs_site, 'PHP', ['php']), '-d', 'opcache.revalidate_freq=0', '-S', f'127.0.0.1:{self.docs_port}', '-t', str(self.entry), str(docs_router)],
            env=os.environ | {'PHP_CLI_SERVER_WORKERS': '3'}, stdout=self.log, stderr=self.log, start_new_session=True)
        self.constants = constants
        self.set_docs_host(f'{DOCS}:{self.proxy.port}')
        self.open_entry()
        deadline = time.monotonic() + 20
        while time.monotonic() < deadline:
            try:
                socket.create_connection(('127.0.0.1', self.docs_port), 1).close()
                return
            except OSError:
                time.sleep(0.05)
        raise AssertionError('PHP server of the documentation did not start')

    def open_entry(self, path=None):
        self.config.write_text(f'{path or self.root}\n')

    def set_docs_host(self, value, **constants):
        """None leaves the constant out."""
        self.configure(**{'WP_HOME': self.base, 'WP_SITEURL': self.base, **self.constants, **constants,
                          **({} if value is None else {'BIOCO_DOCS_HOST': value})})

    def client(self, role=None):
        client = Browser(self)
        if role:
            client.login(role)
        return client

    def close(self):
        if hasattr(self, 'proxy'):
            self.proxy.close()
        if getattr(self, 'docs_process', None):
            os.killpg(self.docs_process.pid, signal.SIGTERM)
            self.docs_process.wait(timeout=10)
        super().close()


def free_port():
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0))
        return sock.getsockname()[1]


class TLSProxy:
    def __init__(self, directory, targets):
        self.targets = targets
        certificate, key = directory / 'tls.crt', directory / 'tls.key'
        subprocess.run(['openssl', 'req', '-x509', '-newkey', 'rsa:2048', '-nodes', '-days', '2', '-subj', '/CN=' + MAIN,
                        '-addext', f'subjectAltName=DNS:{MAIN},DNS:{DOCS}', '-keyout', str(key), '-out', str(certificate)],
                       check=True, capture_output=True)
        self.context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        self.context.load_cert_chain(certificate, key)
        self.context.sni_callback = lambda sock, name, _: setattr(sock, 'name', name)
        self.server = socket.create_server(('127.0.0.1', 0), backlog=64)
        self.port = self.server.getsockname()[1]
        threading.Thread(target=self.accept, daemon=True).start()

    def accept(self):
        while True:
            try:
                client, _ = self.server.accept()
            except OSError:
                return
            threading.Thread(target=self.serve, args=(client,), daemon=True).start()

    def serve(self, raw):
        try:
            client = self.context.wrap_socket(raw, server_side=True)
            server = socket.create_connection(('127.0.0.1', self.targets[getattr(client, 'name', None) or MAIN]))
        except OSError:
            raw.close()
            return
        # One thread for both directions: a TLS connection must not be used by two at once.
        ends = {client: server, server: client}
        try:
            while True:
                ready = [client] if client.pending() else select.select(list(ends), [], [])[0]
                for source in ready:
                    if not (data := source.recv(65536)):
                        return
                    ends[source].sendall(data)
        except (OSError, ValueError):
            pass
        finally:
            for end in ends:
                end.close()

    def close(self):
        self.server.close()


def two_hosts(tmp_path_factory):
    """Body of the module fixtures, like docs_site()."""
    site = TwoHosts(tmp_path_factory.mktemp('hosts'))
    try:
        yield site
        assert site.php_errors() == []
    finally:
        site.close()
