#!/usr/bin/env python3
"""Turn Markdown pages, with their Git history if they have one, into one import bundle.

  python3 wordpress/scripts/build-docs-bundle.py --source <checkout> --mapping <file.toml> --output <bundle.json>

Needs the packages Markdown and pymdown-extensions. Writes only the bundle; WordPress is
changed later, see wordpress/docs/dokumentation-import.md. Source, mapping and bundle hold
internal text and must stay outside this public repository.
"""
import argparse
from datetime import date
import hashlib
from html import escape, unescape
from html.parser import HTMLParser
import json
import os
from pathlib import Path, PurePosixPath
import re
import subprocess
import sys
import tomllib
from urllib.parse import unquote, urlsplit
from xml.etree import ElementTree

import markdown
from markdown.inlinepatterns import SimpleTagInlineProcessor

REPOSITORY = Path(__file__).resolve().parents[2]
SLUG = re.compile(r'[a-z0-9]+(-[a-z0-9]+)*')
PAGE_KEYS = {'key', 'path', 'title', 'slug', 'section', 'order', 'archived', 'successor', 'old_paths', 'former', 'merges'}
# The import in WordPress refuses more than this, see bioco_docs_import_read().
LONGEST = 200
LARGEST = 1024 * 1024  # characters of one text, as in import.php
EMPTY = 'e69de29bb2d1d6434b8b29ae775ad8c2e48c5391'  # Git's name for a file without content
KEY = re.compile(r'[a-z0-9]+([-/][a-z0-9]+)*')
SCHEMES = {'http', 'https', 'mailto', 'tel'}
INLINE = {'a', 'strong', 'em', 'code', 'del', 'sub', 'sup', 'br'}
TOP = 'seitenanfang'  # id of the main part in template.php
VOID = {'br', 'hr', 'img', 'input'}
HINT_TITLES = {'Note': 'Hinweis', 'Warning': 'Achtung', 'Danger': 'Gefahr', 'Tip': 'Tipp', 'Success': 'Erledigt',
               'Question': 'Frage', 'Example': 'Beispiel', 'Quote': 'Zitat', 'Abstract': 'Übersicht'}


class Problem(Exception):
    """Wrong input. The message is all that the person sees."""


# --- Source -----------------------------------------------------------------

class Checkout:
    """Pages of one directory: committed ones from Git, all others from disk."""

    def __init__(self, root, docs_dir):
        self.root, self.docs, self.trees, self.parents, self.names = root, docs_dir, {}, {}, {}
        top = subprocess.run(['git', '-C', str(root), 'rev-parse', '--show-toplevel'], text=True, capture_output=True)
        self.has_git = top.returncode == 0 and Path(top.stdout.strip()).resolve() == root
        self.tracked = set()
        if self.has_git and self.run('rev-list', '-n1', '--all'):
            self.tracked = set(self.run('ls-tree', '-r', '-z', '--name-only', 'HEAD').split('\0'))
            if self.run('rev-parse', '--is-shallow-repository').strip() == 'true':
                raise Problem('Der Git-Klon ist unvollständig (shallow). Bitte vollständig klonen.')

    def run(self, *args):
        result = subprocess.run(['git', '-C', str(self.root), '-c', 'core.quotepath=off', *args], capture_output=True)
        if result.returncode:
            raise Problem('Git: ' + result.stderr.decode('utf-8', 'replace').strip())
        return result.stdout.decode('utf-8', 'replace')

    def name(self, path):
        return str(PurePosixPath(self.docs) / path)

    def files(self):
        """Paths below the documentation directory."""
        base = self.file('')
        found = {file.relative_to(base).as_posix() for file in base.rglob('*') if file.is_file() and file.resolve() == file}
        prefix = '' if self.docs in ('', '.') else self.name('') + '/'
        return found | {name[len(prefix):] for name in self.tracked if name and name.startswith(prefix)}

    def file(self, path):
        """The one way to a file on disk. The root is resolved, so any difference is a symbolic link."""
        file = self.root / self.name(path)
        if file.resolve() != file:
            raise Problem(f'{self.name(path)}: Symbolische Links sind nicht erlaubt.')
        return file

    def current(self, path):
        file = self.file(path)
        return file.read_text('utf-8') if file.is_file() else None

    def live(self, path):
        """Present text: from HEAD if the page is committed, otherwise from disk."""
        name = self.name(path)
        return self.run('show', 'HEAD:' + name) if name in self.tracked else self.current(path)

    def history(self, path, former=None, merges=None):
        """
        Oldest first: commit, date, author, path at that time and text. `former` names the
        earlier path if a move changed so much text that Git sees two different files. `merges`
        names, by commit, the parents of a merge that hold this page.
        """
        name = self.name(path)
        if name not in self.tracked:
            return []
        committed = self.live(path)
        if self.current(path) != committed.replace('\r\n', '\n') and self.current(path) != committed:
            raise Problem(f'{name} hat Änderungen ohne Commit. Bitte zuerst committen oder verwerfen.')
        choices, used = merges or {}, set()
        versions = self.walk('HEAD', name, choices, used)
        if not versions:
            raise Problem(f'{name}: Git nennt keinen Commit für diese Seite.')
        if former:
            # The last commit before the page that still had the old file.
            first = versions[0]['commit']
            ends = self.run('log', '--full-history', '--diff-filter=AM', '--format=%H', first, '--', self.name(former)).split()
            earlier = next((self.walk(end, self.name(former), choices, used) for end in ends if end != first), None)
            if not earlier:
                raise Problem(f'{path}: former {former} gab es vor dem ersten Commit der Seite nicht.')
            versions = earlier + versions
        if set(choices) - used:
            raise Problem(f'{path}: merges nennt einen Commit, der kein Merge dieser Seite ist: {", ".join(sorted(set(choices) - used))}')
        return versions

    def walk(self, end, name, choices, used):
        """Follows the page from its present path back through every parent, also across moves."""
        commits = [line.split('\x1f') for line in self.run('log', '--date-order', '--format=%H%x1f%P%x1f%aI%x1f%an', end).splitlines()]
        self.parents.update((commit, parents.split()) for commit, parents, *_ in commits)
        paths, found = {commits[0][0]: name}, []
        for commit, _, when, author in commits:  # children before their parents
            if commit not in paths:
                continue
            path, parents = paths[commit], self.parents[commit]
            before = self.earlier(commit, path, choices)
            used |= {commit} if len(parents) > 1 else set()
            for parent, old in zip(parents, before):
                if old and paths.setdefault(parent, old) != old:
                    raise Problem(f'{name}: Im Commit {parent} kommen zwei Seiten als frühere Fassung in Frage: {old} und {paths[parent]}.')
            now = (path, self.tree(commit)[path])
            if not parents or any(now != (old, self.tree(parent).get(old)) for parent, old in zip(parents, before)):
                found.append({'commit': commit, 'date': when, 'author': 'Unbekannt' if '@' in author else author, 'name': path,
                              'text': self.run('show', f'{commit}:{path}'), 'merge': len(parents) > 1})
        versions = []
        for version in reversed(found):
            same = versions and (versions[-1]['name'], versions[-1]['text']) == (version['name'], version['text'])
            if not (version.pop('merge') and same):  # Such a merge only takes over what comes right before it.
                versions.append(version)
        return versions

    def earlier(self, commit, path, choices):
        """
        Path of the page in each parent of a commit, or None. A merge can bring together pages
        that only share a path or some text. Its parents therefore count only if all of them
        have the same document, or if the mapping names those that do.
        """
        parents = self.parents[commit]
        before = [self.path_in(parent, commit, path) for parent in parents]
        if len(parents) < 2:
            return before
        origins = {number: self.origins(parents[number], old, choices) for number, old in enumerate(before) if old}
        for number in set(range(len(parents))) - set(origins):
            # Git compares two commits. A page that was moved and rewritten in several steps is
            # found by its origin: the merge drops the path, and the other side knows it.
            for known in list(origins.values()):
                gone = {old for _, old in known if old in self.tree(parents[number]) and old not in self.tree(commit)}
                same = [old for old in gone if self.origins(parents[number], old, choices) & known]
                if len(same) == 1:
                    before[number] = same[0]
                    origins[number] = self.origins(parents[number], same[0], choices)
                    break
        if commit in choices:
            chosen = {number - 1 for number in choices[commit]}
            if not chosen <= set(origins):
                raise Problem(f'{path}: merges nennt für {commit} einen Vorgänger, der diese Seite nicht enthält.')
            return [old if number in chosen else None for number, old in enumerate(before)]
        groups = []
        for known in origins.values():
            joined = [group for group in groups if group & known]
            groups = [group for group in groups if not group & known] + [known.union(*joined)]
        if len(groups) > 1:
            found = ', '.join(f'{number + 1} = {before[number]} in {parents[number][:7]}' for number in sorted(origins))
            raise Problem(f'{path}: Im Merge {commit} kommen Seiten ohne gemeinsamen Ursprung zusammen: {found}. '
                          f'Welche Vorgänger gehören zu dieser Seite? In der Zuordnung festlegen, zum Beispiel: merges = {{ "{commit}" = [1] }}')
        return before

    def origins(self, commit, path, choices):
        """
        Everything that this page comes from: (commit, path) and (text, path). Two pages are the
        same document if they share one of these. The same text at the same path counts because
        a cherry-pick leaves nothing else. An empty file proves nothing.
        """
        found, left = set(), [(commit, path)]
        while left:
            commit, path = step = left.pop()
            if step in found:
                continue
            found |= {step} | ({(self.tree(commit)[path], path)} - {(EMPTY, path)})
            for number, parent in enumerate(self.parents[commit]):
                old = self.path_in(parent, commit, path)
                if old and number + 1 in choices.get(commit, [number + 1]):
                    left.append((parent, old))
        return found

    def tree(self, commit):
        """Path -> blob of all files in a commit."""
        if commit not in self.trees:
            lines = self.run('ls-tree', '-r', '-z', commit).split('\0')[:-1]
            self.trees[commit] = {line.split('\t', 1)[1]: line.split()[2] for line in lines}
        return self.trees[commit]

    def path_in(self, parent, commit, path):
        """Path that a page of the commit had in this parent, or None if it did not exist yet."""
        step = (parent, commit, path)
        if step not in self.names:
            self.names[step] = self.compare(*step)
        return self.names[step]

    def compare(self, parent, commit, path):
        if self.tree(parent).get(path) == self.tree(commit)[path]:
            return path
        moves = self.run('diff-tree', '-r', '-z', '--break-rewrites', '--find-renames', '--diff-filter=R', '--name-status', parent, commit).split('\0')
        return dict(zip(moves[2::3], moves[1::3])).get(path) or (path if path in self.tree(parent) else None)

    def deleted(self):
        """Pages that once existed and are gone. They may be the former path of another one."""
        if not self.tracked:
            return set()
        names = self.run('log', '--no-renames', '--name-only', '--diff-filter=D', '--format=', '-z', 'HEAD').split('\0')
        paths = {self.docs_path(name) for name in names if name.endswith('.md') and name not in self.tracked}
        return paths - {None}

    def docs_path(self, name):
        """Path below the documentation directory, or None for a file from outside it."""
        try:
            return PurePosixPath(name).relative_to(self.docs).as_posix()
        except ValueError:
            return None


def read_mapping(file):
    try:
        mapping = tomllib.loads(file.read_text('utf-8'))
    except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError) as error:
        raise Problem(f'Zuordnung nicht lesbar: {error}')
    unknown = set(mapping) - {'source', 'docs_dir', 'site_url', 'pages', 'links'}
    if unknown:
        raise Problem('Unbekannte Angabe in der Zuordnung: ' + ', '.join(sorted(unknown)))
    if not SLUG.fullmatch(str(mapping.get('source', ''))):
        raise Problem('source fehlt oder enthält andere Zeichen als a-z, 0-9 und Bindestrich.')
    if not isinstance(mapping.get('pages'), list) or not mapping['pages'] or not all(isinstance(page, dict) for page in mapping['pages']):
        raise Problem('Die Zuordnung enthält keine Seiten. Jede Seite beginnt mit [[pages]].')
    docs = mapping.get('docs_dir', 'docs')
    if not isinstance(docs, str) or PurePosixPath(docs).is_absolute() or '..' in PurePosixPath(docs).parts or PurePosixPath(docs).as_posix() != docs:
        raise Problem(f'docs_dir muss ein Verzeichnis innerhalb der Quelle sein: {docs}')
    site = urlsplit(str(mapping.get('site_url', 'https://none.invalid')))
    if site.scheme not in ('http', 'https') or not site.hostname:
        raise Problem('site_url muss mit https:// beginnen.')
    seen = set()
    for page in mapping['pages']:
        path = str(page.get('path', ''))
        unknown = set(page) - PAGE_KEYS
        if unknown:
            raise Problem(f'{path}: unbekannte Angabe {", ".join(sorted(unknown))}')
        parts = PurePosixPath(path)
        if parts.is_absolute() or '..' in parts.parts or parts.suffix != '.md' or parts.as_posix() != path:
            raise Problem(f'Ungültiger Pfad: {path or "(leer)"}')
        for key in ('key', 'title', 'slug', 'section'):
            if not isinstance(page.get(key), str) or not page[key].strip():
                raise Problem(f'{path}: {key} fehlt.')
            if len(page[key]) > LONGEST:
                raise Problem(f'{path}: {key} ist länger als {LONGEST} Zeichen.')
        if not KEY.fullmatch(page['key']):
            raise Problem(f'{path}: ungültiger Schlüssel {page["key"]!r}, erlaubt sind a-z, 0-9, Bindestrich und Schrägstrich.')
        for slug in filter(None, (page['slug'], page.get('successor'))):
            if not isinstance(slug, str) or not SLUG.fullmatch(slug):
                raise Problem(f'{path}: ungültige Adresse {slug!r}, erlaubt sind a-z, 0-9 und Bindestrich.')
        if page.get('successor') == page['slug']:
            raise Problem(f'{path}: Eine Seite kann nicht ihre eigene Nachfolgeseite sein.')
        if type(page.get('order', 0)) is not int:
            raise Problem(f'{path}: order muss eine ganze Zahl sein.')
        merges = page.get('merges', {})
        if not isinstance(merges, dict) or not all(re.fullmatch('[0-9a-f]{40}', commit) and isinstance(numbers, list) and numbers
                and all(type(number) is int and number > 0 for number in numbers) and len(set(numbers)) == len(numbers) for commit, numbers in merges.items()):
            raise Problem(f'{path}: merges braucht pro Merge den vollständigen Commit und die Nummern der Vorgänger, zum Beispiel {{ "<Commit>" = [1] }}.')
        archived = page.get('archived', '')
        try:
            page['archived'] = date.fromisoformat(str(archived)).isoformat() if archived else ''
        except ValueError:
            raise Problem(f'{path}: archived ist kein Datum: {archived}')
        for value in ('key ' + page['key'], 'path ' + path, 'slug ' + page['slug']):
            if value in seen:
                raise Problem('Doppelt in der Zuordnung: ' + value)
            seen.add(value)
    for target, slug in mapping.get('links', {}).items():
        if not isinstance(slug, str) or not SLUG.fullmatch(slug):
            raise Problem(f'links: ungültige Adresse {slug!r} für {target}')
    return mapping


# --- Markdown ---------------------------------------------------------------

class Element:
    def __init__(self, tag, attributes=()):
        self.tag, self.attributes, self.children = tag, dict(attributes), []

    @property
    def classes(self):
        return (self.attributes.get('class') or '').split()

    def text(self):
        return ''.join(child if isinstance(child, str) else child.text() for child in self.children)

    def all(self, tag):
        for child in self.children:
            if isinstance(child, Element):
                if child.tag == tag:
                    yield child
                yield from child.all(tag)


class Tree(HTMLParser):
    """Reads the output of the Markdown package. Raw HTML of the author is text by then."""

    def __init__(self, html):
        super().__init__(convert_charrefs=True)
        self.root = Element('root')
        self.stack = [self.root]
        self.feed(html)
        self.close()

    def handle_starttag(self, tag, attributes):
        element = Element(tag, attributes)
        self.stack[-1].children.append(element)
        if tag not in VOID:
            self.stack.append(element)

    def handle_startendtag(self, tag, attributes):
        self.stack[-1].children.append(Element(tag, attributes))

    def handle_endtag(self, tag):
        if tag not in VOID and len(self.stack) > 1 and self.stack[-1].tag == tag:
            self.stack.pop()

    def handle_data(self, data):
        self.stack[-1].children.append(data)


class LineBreak(SimpleTagInlineProcessor):
    def handleMatch(self, match, data):
        return ElementTree.Element('br'), match.start(0), match.end(0)


def separate_blocks(text):
    """A list or code block directly below a sentence is one, as on GitHub. The package wants an empty line."""
    result, fence = [], None
    item = re.compile(r'( *)(?:[*+-]|1\.) +\S')
    for line in text.split('\n'):
        mark = re.match(r' *(`{3,}|~{3,})', line)
        opens = mark and fence is None
        if mark and (fence is None or line.strip() == fence):
            fence = mark[1] if fence is None else None
        above = result[-1] if result else ''
        match = opens and re.match('( *)', line) or fence is None and not mark and item.match(line)
        if (match and above.strip() and not re.match(r' *(?:[*+-]|\d+\.) ', above)
                and len(above) - len(above.lstrip()) == len(match[1])):
            result.append('')
        result.append(line)
    return '\n'.join(result)


def parse(text):
    """The dialect of the existing pages: MkDocs with admonitions, tables, fences and task lists."""
    text = re.sub(r'\A---\n.*?\n---\n', '', text.replace('\r\n', '\n').lstrip('\ufeff'), flags=re.S)
    text = separate_blocks(text)
    parser = markdown.Markdown(
        extensions=['toc', 'tables', 'admonition', 'pymdownx.highlight', 'pymdownx.superfences', 'pymdownx.tasklist',
                    'pymdownx.tabbed'],
        extension_configs={'toc': {'marker': ''}, 'pymdownx.highlight': {'use_pygments': False}}, output_format='html')
    # A list that starts with 3 keeps its numbers.
    parser.parser.blockprocessors['olist'].LAZY_OL = False
    # Without these two, HTML in the Markdown is ordinary text.
    parser.preprocessors.deregister('html_block')
    parser.inlinePatterns.deregister('html')
    parser.inlinePatterns.register(LineBreak(r'()<br\s*/?>', 'br'), 'br', 95)
    parser.inlinePatterns.register(Comment(r'()<!--.*?-->', ''), 'comment', 94)
    return Tree(parser.convert(text)).root


class Comment(SimpleTagInlineProcessor):
    """Editorial comments were invisible and stay out."""

    def handleMatch(self, match, data):
        return '', match.start(0), match.end(0)


def attributes_json(attributes):
    """Attributes of a block, escaped like serialize_block_attributes() of WordPress."""
    text = json.dumps(attributes, ensure_ascii=False, separators=(',', ':'))
    for char, code in (('--', '\\u002d\\u002d'), ('<', '\\u003c'), ('>', '\\u003e'), ('&', '\\u0026'), ('\\"', '\\u0022')):
        text = text.replace(char, code)
    return text


def block(name, html, **attributes):
    return f'<!-- wp:{name} {attributes_json(attributes) + " " if attributes else ""}-->{html}<!-- /wp:{name} -->'


class Converter:
    """One version of one page. Collects what a person has to look at."""

    def __init__(self, text, resolve, site=None):
        self.resolve, self.site = resolve, site
        self.images, self.links, self.unresolved, self.anchors, self.sections, self.unknown = [], [], [], set(), set(), set()
        self.waiting = []
        root = parse(text)
        first = next((child for child in root.children if isinstance(child, Element)), None)
        self.title = self.title_anchor = ''
        if first is not None and first.tag == 'h1':
            self.title = ' '.join(first.text().split())
            self.title_anchor = first.attributes.get('id') or ''
            self.anchors |= {self.title_anchor, TOP}
            root.children.remove(first)
        self.content = '\n\n'.join(self.blocks(root.children))

    def blocks(self, nodes):
        result, inline = [], []

        def flush():
            result.extend(self.paragraph(inline))
            inline.clear()

        for node in nodes:
            if isinstance(node, str) or node.tag in INLINE | {'img', 'input'}:
                inline.append(node)
                continue
            flush()
            result += self.block(node)
        flush()
        return result

    def paragraph(self, nodes):
        html = self.inline(nodes)
        return ([block('paragraph', f'<p>{html}</p>')] if html else []) + self.take_images()

    def block(self, node):
        tag = node.tag
        if tag == 'p':
            return self.paragraph(node.children)
        if re.fullmatch('h[1-6]', tag):
            level = max(2, int(tag[1]))
            anchor = node.attributes.get('id', '')
            self.anchors.add(anchor)
            self.sections.add(anchor)
            html = self.inline(node.children)
            attributes = {} if level == 2 else {'level': level}
            return [block('heading', f'<h{level} class="wp-block-heading" id="{escape(anchor)}">{html}</h{level}>', **attributes)] + self.take_images()
        if tag in ('ul', 'ol'):
            return [self.list(node)]
        if tag == 'table':
            return self.table(node)
        if tag == 'pre':
            code = escape(node.text().rstrip('\n'), quote=False)
            return [block('code', f'<pre class="wp-block-code"><code>{code}</code></pre>')]
        if tag == 'blockquote':
            return [block('quote', '<blockquote class="wp-block-quote">' + '\n\n'.join(self.blocks(node.children)) + '</blockquote>')]
        if tag == 'hr':
            return [block('separator', '<hr class="wp-block-separator has-alpha-channel-opacity"/>')]
        if tag == 'div' and 'admonition' in node.classes:
            return [self.hint(node)]
        if tag == 'label':
            return [block('paragraph', f'<p><strong>{self.inline(node.children)}</strong></p>')]
        if tag != 'div':
            self.unknown.add(tag)
        return self.blocks(node.children)

    def hint(self, node):
        kind = next((name for name in node.classes if name != 'admonition'), 'note')
        inner = []
        for child in node.children:
            if isinstance(child, Element) and 'admonition-title' in child.classes:
                title = self.inline(child.children)
                if title == kind.capitalize():
                    title = HINT_TITLES.get(title, title)
                inner.append(block('paragraph', f'<p><strong>{title}</strong></p>'))
            else:
                inner += self.blocks([child])
        name = f'hinweis hinweis-{re.sub("[^a-z0-9-]", "", kind.lower())}'
        return block('group', f'<div class="wp-block-group {name}">' + '\n\n'.join(inner) + '</div>', className=name)

    def list(self, node):
        ordered, start, items = node.tag == 'ol', node.attributes.get('start'), []
        for item in node.children:
            if not isinstance(item, Element):
                continue
            children, lead = list(item.children), []
            while children and (isinstance(children[0], str) or children[0].tag in INLINE | {'img', 'input'}):
                lead.append(children.pop(0))
            if not any(child.strip() if isinstance(child, str) else True for child in lead) and children and children[0].tag == 'p':
                lead = children.pop(0).children
            html = self.inline(lead)
            inner = self.take_images() + self.blocks(children)
            items.append(block('list-item', f'<li>{html}{(chr(10) * 2).join(inner)}</li>'))
        attributes = {'ordered': True} if ordered else {}
        if ordered and start and start != '1':
            attributes['start'] = int(start)
        tag = 'ol' if ordered else 'ul'
        begin = f' start="{int(start)}"' if 'start' in attributes else ''
        return block('list', f'<{tag}{begin} class="wp-block-list">' + '\n\n'.join(items) + f'</{tag}>', **attributes)

    def table(self, node):
        html = ''
        for part in ('thead', 'tbody'):
            rows = ''
            for row in (row for group in node.all(part) for row in group.all('tr')):
                cells = ''
                for cell in row.children:
                    if not isinstance(cell, Element):
                        continue
                    align = re.search(r'text-align:\s*(center|right)', cell.attributes.get('style') or '')
                    extra = f' class="has-text-align-{align[1]}" data-align="{align[1]}"' if align else ''
                    cells += f'<{cell.tag}{extra}>{self.inline(cell.children)}</{cell.tag}>'
                rows += f'<tr>{cells}</tr>'
            # An empty row group would make the block invalid in the editor.
            html += f'<{part}>{rows}</{part}>' if rows else ''
        return [block('table', f'<figure class="wp-block-table"><table>{html}</table></figure>', hasFixedLayout=False)] + self.take_images()

    def take_images(self):
        """Images stand alone behind the text they were in. WordPress replaces the marker (#356)."""
        taken, self.waiting = self.waiting, []
        return [f'<!-- wp:bioco/import-image {attributes_json(image)} /-->' for image in taken]

    def inline(self, nodes):
        html = ''.join(self.inline_node(node) for node in nodes)
        # Line breaks of the source are spaces. Spaces inside of code are part of it.
        html = ''.join(part.replace('\n', ' ') if part.startswith('<code>') else re.sub(r'\s+', ' ', part)
                       for part in re.split(r'(<code>.*?</code>)', html, flags=re.S)).strip()
        return re.sub(r'^(<br>\s*)+|(\s*<br>)+$', '', html)

    def inline_node(self, node):
        if isinstance(node, str):
            return escape(node, quote=False)
        if node.tag == 'br':
            return '<br>'
        if node.tag == 'input' and node.attributes.get('type') != 'checkbox':
            return ''
        if node.tag == 'input':
            return '☑ ' if 'checked' in node.attributes else '☐ '
        if node.tag == 'img':
            image = {'path': unquote(node.attributes.get('src') or ''), 'alt': node.attributes.get('alt') or ''}
            self.images.append(image)
            self.waiting.append(image)
            return ''
        html = ''.join(self.inline_node(child) for child in node.children)
        if node.tag == 'a':
            target = self.link(node.attributes.get('href') or '')
            return f'<a href="{escape(target)}">{html}</a>' if target and html.strip() else html
        if node.tag not in INLINE:
            return html
        return f'<{node.tag}>{html}</{node.tag}>' if html else ''

    def link(self, address):
        try:
            parts = urlsplit(address)
        except ValueError:
            self.unresolved.append(address)
            return None
        if self.site and parts.scheme in ('http', 'https') and parts.netloc == self.site.netloc:
            parts = parts._replace(scheme='', netloc='', path='/' + parts.path.removeprefix(self.site.path).lstrip('/'))
        if parts.scheme or parts.netloc:
            if parts.scheme in SCHEMES or (parts.netloc and not parts.scheme):
                return address
            self.unresolved.append(address)
            return None
        if not parts.path:
            if parts.fragment:
                self.links.append((address, None, parts.fragment))
            return address if parts.fragment else None
        slug = self.resolve(unquote(parts.path))
        if slug is None:
            self.unresolved.append(address)
            return None
        self.links.append((address, slug, parts.fragment))
        return 'bioco-doc:' + slug + ('#' + parts.fragment if parts.fragment else '')


def lead_to_top(content, own, titles, sections):
    """
    The first heading is the title and stands outside of the text, so its anchor is the top.
    `titles` also has earlier titles. A section with the same anchor comes first.
    """
    def top(match):
        slug, anchor = match[1] or own, unquote(unescape(match[2]))
        return f'href="{"bioco-doc:" + match[1] if match[1] else ""}#{TOP}"' if anchor in titles.get(slug, set()) - sections.get(slug, set()) else match[0]
    return re.sub(r'href="(?:bioco-doc:([a-z0-9-]+))?#([^"]+)"', top, content)


# --- Bundle -----------------------------------------------------------------

def public_path(path):
    """Address on the old site: seo/index.md is /seo/, seo/plan.md is /seo/plan/."""
    parts = PurePosixPath(path).with_suffix('').parts
    parts = parts[:-1] if parts[-1] == 'index' else parts
    return '/' + ''.join(part + '/' for part in parts)


def normal(path):
    return os.path.normpath(path).replace(os.sep, '/')


def build(root, mapping, notes):
    source = Checkout(root, mapping.get('docs_dir', 'docs'))
    files = source.files()
    mapped = {}
    for page in mapping['pages']:
        if page['path'] not in files:
            raise Problem(f'Seite nicht gefunden: {page["path"]}')
        history = source.history(page['path'], page.get('former'), page.get('merges'))
        for version in history:
            version['path'] = source.docs_path(version['name'])
        mapped[page['path']] = history
    # The present page at a path wins over one that was there before.
    former = {version['path']: page['slug'] for page in mapping['pages'] for version in mapped[page['path']] if version['path']}
    known = former | {normal(path): slug for path, slug in mapping.get('links', {}).items()} | {
        page['path']: page['slug'] for page in mapping['pages']}
    by_address = {public_path(path): slug for path, slug in known.items() if path.endswith('.md')}

    def resolver(path):
        def resolve(target):
            full = normal(target.lstrip('/') if target.startswith('/') else str(PurePosixPath(path).parent / target))
            # Pages may also link to the address that the old site gave a page.
            relative = target if target.startswith('/') else public_path(path) + target
            address = '/' + normal(relative).strip('/.') + '/'
            return known.get(full) or (by_address.get(address.replace('//', '/')) if not target.endswith('.md') else None)
        return resolve

    site = urlsplit(mapping['site_url']) if 'site_url' in mapping else None
    pages, results, owner, titles = [], {}, {}, {}
    for page in mapping['pages']:
        path, versions = page['path'], []
        for version in mapped[path]:
            result = Converter(version['text'], resolver(version['path'] or path), site)
            titles.setdefault(page['slug'], set()).add(result.title_anchor)
            versions.append({'date': version['date'], 'author': version['author'], 'commit': version['commit'],
                             'hash': hashlib.sha256(version['text'].encode()).hexdigest(),
                             'title': result.title or page['title'].strip(), 'content': result.content,
                             'unresolved': result.unresolved, 'sections': result.sections})
        result = Converter(source.live(path), resolver(path), site)
        titles.setdefault(page['slug'], set()).add(result.title_anchor)
        results[page['slug']] = result
        old = [path] if versions else []
        old += [version['path'] for version in reversed(mapped[path]) if version['path']]
        old_paths = list(dict.fromkeys([public_path(item) for item in old] + page.get('old_paths', [])))
        images = [image | {'found': normal(str(PurePosixPath(path).parent / image['path'])) in files} for image in result.images]
        pages.append({'key': page['key'], 'title': page['title'].strip(), 'slug': page['slug'],
                      'section': page['section'].strip(), 'order': page.get('order', 0), 'archived': page['archived'],
                      'successor': page.get('successor', ''), 'old_paths': old_paths, 'content': result.content,
                      'images': images, 'unresolved': result.unresolved, 'versions': versions})
        if result.unknown:
            notes.append(f'{path}: nicht unterstützte Elemente nur als Text: {", ".join(sorted(result.unknown))}')
    current = {public_path(page['path']): page['slug'] for page in mapping['pages']}
    names = {page['slug']: page['path'] for page in mapping['pages']}
    for page in pages:
        sections = {slug: result.sections for slug, result in results.items()}
        for text in [page, *page['versions']]:
            own = {page['slug']: text.pop('sections', sections[page['slug']])}
            text['content'] = lead_to_top(text['content'], page['slug'], titles, sections | own)
            where = f'{names[page["slug"]]}, ' + (f'Commit {text["commit"][:7]}' if 'commit' in text else 'heutiger Text')
            if max(len(text['title']), len(text.get('author', ''))) > LONGEST:
                raise Problem(f'{where}: Titel oder Autorenname ist länger als {LONGEST} Zeichen. So weist WordPress das Paket ab.')
            if len(text['content']) > LARGEST:
                raise Problem(f'{where}: Der Text ist grösser als 1 MB. So weist WordPress das Paket ab.')
        for address, slug, anchor in results[page['slug']].links:
            target = results.get(slug or page['slug'])
            if anchor and target and unquote(anchor) not in target.anchors | titles[slug or page['slug']]:
                page['unresolved'].append(address)
        # An address belongs to one page: the present one, otherwise the first in the mapping.
        page['old_paths'] = [path for path in page['old_paths']
                             if current.get(path, page['slug']) == page['slug'] and owner.setdefault(path, page['slug']) == page['slug']]
    for path in sorted(files):
        if path.endswith('.md') and path not in mapped:
            notes.append('Nicht in der Zuordnung: ' + path)
    notes += [f'Früher vorhanden, in keinem Verlauf enthalten: {path}' for path in sorted(source.deleted() - set(former))]
    return {'format': 1, 'source': mapping['source'], 'pages': pages}


def report(bundle, notes):
    versions = sum(len(page['versions']) for page in bundle['pages'])
    lines = [f'{len(bundle["pages"])} Seiten, {versions} Fassungen aus Git']
    for page in bundle['pages']:
        older = sum(len(version['unresolved']) for version in page['versions'][:-1])
        lines.append(f'- {page["key"]} -> {page["slug"]}: {len(page["versions"]) or "ohne"} Fassungen')
        lines += [f'    Link ohne Ziel: {address}' for address in page['unresolved']]
        lines += [f'    {older} Links ohne Ziel in älteren Fassungen'] if older else []
        old_images = sum(version['content'].count('<!-- wp:bioco/import-image') for version in page['versions'][:-1])
        lines += [f'    {old_images} Bilder nur in älteren Fassungen, nicht übernommen'] if old_images else []
        lines += [f'    Bild nicht übernommen: {image["path"]}{"" if image["found"] else " (fehlt auch in der Quelle)"}' for image in page['images']]
    return '\n'.join(lines + notes)


def main():
    parser = argparse.ArgumentParser(description='Baut aus Markdown-Seiten ein Paket für den Import in die Dokumentation.')
    for name, text in (('source', 'Verzeichnis mit den Seiten, meist ein Git-Klon'), ('mapping', 'Zuordnung als TOML-Datei'),
                       ('output', 'Zieldatei des Pakets')):
        parser.add_argument('--' + name, required=True, type=Path, help=text)
    options = parser.parse_args()
    try:
        source, mapping, output = (path.resolve() for path in (options.source, options.mapping, options.output))
        for path in (source, mapping, output):
            if path.is_relative_to(REPOSITORY):
                raise Problem(f'{path} liegt in diesem öffentlichen Repository. Bitte ein anderes Verzeichnis wählen.')
        if not source.is_dir():
            raise Problem(f'Verzeichnis nicht gefunden: {source}')
        notes = []
        bundle = build(source, read_mapping(mapping), notes)
        text = json.dumps(bundle, ensure_ascii=False, indent=1)
        output.unlink(missing_ok=True)
        with open(os.open(output, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), 'w', encoding='utf-8') as file:
            file.write(text)
    except (Problem, OSError, UnicodeDecodeError) as error:
        sys.exit(f'Fehler: {error}')
    print(report(bundle, notes))


if __name__ == '__main__':
    main()
