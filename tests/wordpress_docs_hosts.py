"""The disposable WordPress of wordpress_docs_site.py on two real hostnames (#358).

https://bioco.test and https://docs.bioco.test lead to the same document root. TLS ends in
a small proxy with its own certificate, so that Secure cookies behave as in production.
Needs the openssl command beside the requirements of wordpress_docs_site.py.
"""
import http.client
import http.cookiejar
import re
import shutil
import socket
import ssl
import subprocess
import threading
from urllib.parse import parse_qs, urlsplit
from urllib.request import HTTPCookieProcessor, HTTPSHandler, build_opener

from wordpress_docs_site import Client, NoRedirect, Site, unavailable

MAIN, DOCS = 'bioco.test', 'docs.bioco.test'
SESSION, STATE = '__Host-bioco-docs', '__Host-bioco-docs-login'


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

    def follow(self, response, limit=8):
        """Follow redirects like a browser. Returns the answer and all addresses on the way."""
        way = []
        while response.location:
            assert len(way) < limit, way
            way.append(response.location)
            response = self.get(response.location)
        return response, way

    def code_address(self, path='/'):
        """Go from the documentation to the point where the browser would hand in the code."""
        ask = self.docs(path)
        assert ask.status == 302 and urlsplit(ask.location).netloc == urlsplit(self.site.base).netloc, ask.text
        issued = self.get(ask.location)
        assert parse_qs(urlsplit(issued.location or '').query).get('code'), (issued.status, issued.location, issued.text)
        return issued.location

    def open_docs(self, path='/'):
        response, _ = self.follow(self.docs(path))
        assert response.status == 200 and self.cookie(SESSION), response.text
        return response

    def log_out_of_docs(self):
        page = self.docs('/').text
        token = re.search(r'name="token" value="([a-f0-9]{64})"', page)[1]
        return self.request('POST', self.site.docs + '/konto/abmelden/', {'token': token})


class TwoHosts(Site):
    def __init__(self, directory, **constants):
        if not shutil.which('openssl'):
            unavailable('The openssl command is required')
        super().__init__(directory)
        self.proxy = TLSProxy(self.root.parent, self.port)
        self.base = f'https://{MAIN}:{self.proxy.port}'
        self.docs = f'https://{DOCS}:{self.proxy.port}'
        router = self.root / 'router.php'
        # What a web server with TLS tells PHP.
        router.write_text(router.read_text().replace(
            '<?php', f"<?php if (str_ends_with($_SERVER['HTTP_HOST'] ?? '', ':{self.proxy.port}')) $_SERVER['HTTPS'] = 'on';", 1))
        self.constants = constants
        self.set_docs_host(f'{DOCS}:{self.proxy.port}')

    def set_docs_host(self, value, **constants):
        """None leaves the constant out."""
        self.configure(WP_HOME=self.base, WP_SITEURL=self.base, **self.constants, **constants,
                       **({} if value is None else {'BIOCO_DOCS_HOST': value}))

    def client(self, role=None):
        client = Browser(self)
        if role:
            client.login(role)
        return client

    def close(self):
        if hasattr(self, 'proxy'):
            self.proxy.close()
        super().close()


class TLSProxy:
    def __init__(self, directory, target):
        self.target = target
        certificate, key = directory / 'tls.crt', directory / 'tls.key'
        subprocess.run(['openssl', 'req', '-x509', '-newkey', 'rsa:2048', '-nodes', '-days', '2', '-subj', '/CN=' + MAIN,
                        '-addext', f'subjectAltName=DNS:{MAIN},DNS:{DOCS}', '-keyout', str(key), '-out', str(certificate)],
                       check=True, capture_output=True)
        self.context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        self.context.load_cert_chain(certificate, key)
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
            server = socket.create_connection(('127.0.0.1', self.target))
        except OSError:
            raw.close()
            return
        request = threading.Thread(target=self.copy, args=(client, server), daemon=True)
        request.start()
        self.copy(server, client)
        for end in (client, server):
            try:
                end.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            end.close()

    @staticmethod
    def copy(source, target):
        try:
            while data := source.recv(65536):
                target.sendall(data)
        except (OSError, ValueError):
            pass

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
