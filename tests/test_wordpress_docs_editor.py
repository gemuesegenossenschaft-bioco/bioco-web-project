"""An account with the lowest role works in the real block editor, in Chromium (#355)."""
import base64

import pytest

from wordpress_docs_site import PASSWORD, create, docs_site, pdf, png, unavailable

site = pytest.fixture(scope='module')(docs_site)


@pytest.fixture
def page(site):
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        unavailable('Playwright with Chromium is required')
    with sync_playwright() as runtime:
        # The full browser: the headless shell has no PDF view.
        browser = runtime.chromium.launch(channel='chromium')
        page = browser.new_page(viewport={'width': 1400, 'height': 1000})
        page.set_default_timeout(30_000)
        page.errors = []
        page.on('pageerror', lambda error: page.errors.append(str(error)))
        page.on('response', lambda response: response.status >= 500 and page.errors.append(f'{response.status} {response.url}'))
        yield page
        browser.close()


def login(page, site, target, role='subscriber'):
    """Follow the real redirect from the documentation to the login and back."""
    page.goto(site.base + target)
    # WordPress moves the focus there after a moment, which would interrupt the typing.
    page.wait_for_function("document.activeElement?.id === 'user_login'")
    page.fill('#user_login', role)
    page.fill('#user_pass', PASSWORD)
    page.click('#wp-submit')
    page.wait_for_url(site.base + target)


def settings(page):
    page.evaluate("""() => {
        const { dispatch } = wp.data;
        dispatch('core/preferences').set('core/edit-post', 'welcomeGuide', false);
        dispatch('core/preferences').set('core', 'enableChoosePatternModal', false);
        dispatch('core/interface').enableComplementaryArea('core', 'edit-post/document');
    }""")


def red_share(page, picture):
    return page.evaluate("""async data => {
        const picture = await createImageBitmap(new Blob([Uint8Array.from(atob(data), c => c.charCodeAt(0))]));
        const canvas = new OffscreenCanvas(picture.width, picture.height).getContext('2d');
        canvas.drawImage(picture, 0, 0);
        const { data: points } = canvas.getImageData(0, 0, picture.width, picture.height);
        let red = 0;
        for (let i = 0; i < points.length; i += 4) if (points[i] > 240 && points[i + 1] < 20 && points[i + 2] < 20) red++;
        return red * 4 / points.length;
    }""", base64.b64encode(picture).decode())


def save(page, button):
    page.get_by_role('region', name='Editor top bar').get_by_role('button', name=button, exact=True).click()


def test_subscriber_writes_classifies_publishes_and_edits(site, page):
    login(page, site, '/dokumentation/')
    page.get_by_role('link', name='Neue Seite').click()
    page.wait_for_function("window.wp?.data?.select('core/editor')?.getCurrentPostType() === 'bioco_doc'")
    settings(page)
    assert page.locator('[id^=et-], [class*=et-builder], .et-fb-button').count() == 0
    page.wait_for_function("wp.data.select('core/block-editor').getSettings().allowedBlockTypes?.length > 10")
    blocks = page.evaluate("wp.data.select('core/block-editor').getSettings().allowedBlockTypes")
    assert 'core/paragraph' in blocks and all(name.startswith('core/') for name in blocks)
    page.evaluate("""() => { wp.data.dispatch('core/editor').editPost({ title: 'Aus dem Editor' });
        wp.data.dispatch('core/block-editor').insertBlocks(wp.blocks.createBlock('core/paragraph', { content: 'Erster Text' })); }""")
    settings(page)  # inserting a block switched to its own tab
    panel = page.get_by_role('button', name='Einordnung')
    if panel.get_attribute('aria-expanded') == 'false':
        panel.click()
    page.get_by_label('Bereich').fill('Redaktion')
    page.get_by_label('Reihenfolge').fill('4')
    save(page, 'Publish')
    page.get_by_role('region', name='Editor publish').get_by_role('button', name='Publish', exact=True).click()
    page.wait_for_function("wp.data.select('core/editor').getCurrentPostAttribute('status') === 'private'")
    client = site.client('editor')
    html = client.get('/dokumentation/aus-dem-editor/').text
    assert 'Erster Text' in html and 'Redaktion' in html.split('<nav id="seiten"')[0] and 'von Name subscriber' in html

    create(client, 'Ersatz')
    page.goto(site.base + '/dokumentation/aus-dem-editor/')
    page.get_by_role('link', name='Bearbeiten').click()
    page.wait_for_function("window.wp?.data?.select('core/editor')?.getCurrentPostId()")
    settings(page)
    page.evaluate("wp.data.dispatch('core/editor').editPost({ title: 'Geändert' })")
    page.get_by_label('Im Archiv').check()
    assert page.get_by_label('Nachfolgeseite').locator('option').all_inner_texts() == ['Keine', 'Ersatz']
    page.get_by_label('Nachfolgeseite').select_option(label='Ersatz')
    save(page, 'Save')
    page.wait_for_function("!wp.data.select('core/editor').isSavingPost() && !wp.data.select('core/editor').isEditedPostDirty()")
    page.goto(site.base + '/dokumentation/aus-dem-editor/')
    assert page.locator('h1').inner_text() == 'Geändert'
    assert 'Archiviert am' in page.locator('main').inner_text()
    assert page.locator('.notice a').get_attribute('href') == site.base + '/dokumentation/ersatz/'
    page.get_by_role('link', name='Versionen').click()
    page.wait_for_selector('.revisions-diff .diff')
    assert 'Archiviert seit' in page.locator('.revisions-diff').inner_text()
    assert page.errors == []


def test_reading_view_fits_a_phone(site, page):
    client = site.client('subscriber')
    cells = ''.join('<td>EineSehrLangeZelleOhneUmbruch</td>' for _ in range(8))
    created = create(client, 'Schmal', f'<!-- wp:table --><figure class="wp-block-table"><table><tbody><tr>{cells}</tr></tbody></table></figure><!-- /wp:table -->'
                     '<!-- wp:code --><pre class="wp-block-code"><code>' + 'x' * 300 + '</code></pre><!-- /wp:code -->')
    login(page, site, '/dokumentation/schmal/')
    page.set_viewport_size({'width': 360, 'height': 740})
    assert page.evaluate('document.documentElement.scrollWidth') <= 360
    page.get_by_role('link', name='Alle Seiten').click()
    assert page.locator('#seiten a[aria-current=page]').is_visible()
    page.get_by_label('Suche').fill('schmal')
    page.get_by_role('button', name='Suchen').click()
    assert page.locator('.results a').inner_text() == 'Schmal'
    assert created['id']


@pytest.mark.parametrize('role', ['subscriber', 'editor', 'administrator'])
def test_picture_and_pdf_survive_upload_save_and_reopen(site, page, role):
    library = []
    page.on('request', lambda request: '/wp/v2/media' in request.url and library.append(request.url))
    login(page, site, '/dokumentation/', role)
    page.get_by_role('link', name='Neue Seite').click()
    page.wait_for_function("window.wp?.data?.select('core/editor')?.getCurrentPostType() === 'bioco_doc'")
    settings(page)
    page.evaluate("""title => { wp.data.dispatch('core/editor').editPost({ title });
        for (const name of ['core/image', 'core/file', 'core/gallery']) wp.data.dispatch('core/block-editor').insertBlocks(wp.blocks.createBlock(name)); }""", f'Mit Bild {role}')
    frame = page.frame_locator('iframe[name=editor-canvas]') if page.locator('iframe[name=editor-canvas]').count() else page
    for kind in ('image', 'file', 'gallery'):
        block = frame.locator(f'[data-type="core/{kind}"]')
        block.get_by_role('button', name='Upload').wait_for()
        assert block.get_by_role('button', name='Media Library').count() == 0, kind

    def choose(kind, *files):
        frame.locator(f'[data-type="core/{kind}"] input[type=file]').first.set_input_files(
            [{'name': name, 'mimeType': mime, 'buffer': data} for name, mime, data in files])

    # The server decides, and its reason reaches the person.
    choose('image', ('falsch.png', 'image/png', b'kein Bild'))
    page.get_by_text('Erlaubt sind Bilder (JPG, PNG, GIF, WebP) und PDF.').first.wait_for()
    choose('image', ('foto.png', 'image/png', png()))
    choose('file', ('Merkblatt.pdf', 'application/pdf', pdf()))
    choose('gallery', ('eins.png', 'image/png', png(seed=1)), ('zwei.png', 'image/png', png(seed=2)))
    blocks = """() => { const all = []; const walk = list => list.forEach(block => { all.push(block); walk(block.innerBlocks); });
        walk(wp.data.select('core/block-editor').getBlocks());
        return all.map(block => ({ name: block.name, valid: block.isValid, id: block.attributes.id || 0, url: block.attributes.url || block.attributes.href || '' })); }"""
    page.wait_for_function(f"""() => {{ const files = ({blocks})().filter(block => block.name !== 'core/gallery');
        return files.length === 4 && files.every(block => block.id && block.url.includes('/dokumentation/datei/')); }}""")
    save(page, 'Publish')
    page.get_by_role('region', name='Editor publish').get_by_role('button', name='Publish', exact=True).click()
    page.wait_for_function("wp.data.select('core/editor').getCurrentPostAttribute('status') === 'private'")
    before = page.evaluate(blocks)

    page.reload()
    page.wait_for_function("wp.data?.select('core/block-editor')?.getBlocks().length === 3")
    after = page.evaluate(blocks)
    # Pages store the addresses without a host.
    assert after == [block | {'url': block['url'].removeprefix(site.base)} for block in before] and all(block['valid'] for block in after)
    assert all(block['url'].startswith('/dokumentation/datei/') for block in after if block['id'])
    frame = page.frame_locator('iframe[name=editor-canvas]') if page.locator('iframe[name=editor-canvas]').count() else page
    picture = frame.locator('[data-type="core/image"] img').first
    picture.wait_for()
    page.wait_for_function("""() => [document, ...[...document.querySelectorAll('iframe')].map(frame => frame.contentDocument)].filter(Boolean)
        .some(doc => [...doc.querySelectorAll('.wp-block-image img')].filter(img => img.naturalWidth > 0).length === 3)""")
    page.evaluate("wp.data.dispatch('core/editor').editPost({ title: wp.data.select('core/editor').getEditedPostAttribute('title') + ' neu' })")
    save(page, 'Save')
    page.wait_for_function("!wp.data.select('core/editor').isSavingPost() && !wp.data.select('core/editor').isEditedPostDirty()")

    page.goto(site.base + f'/dokumentation/mit-bild-{role}/')
    page.wait_for_function("[...document.querySelectorAll('article img')].filter(img => img.complete && img.naturalWidth > 0).length === 3")
    # The page of the PDF is red. Only a working view paints it.
    view = page.locator('article object[type="application/pdf"]')
    view.scroll_into_view_if_needed()
    for _ in range(40):
        if red_share(page, view.screenshot()) > 0.1:
            break
        page.wait_for_timeout(250)
    else:
        raise AssertionError('The PDF is not shown')
    link = page.locator('article .wp-block-file a').first.get_attribute('href')
    assert site.client('subscriber').get(link).body == pdf()
    page.context.clear_cookies()
    assert [page.request.get(site.base + block['url'], max_redirects=0).status for block in after if block['url']] == [302] * 4
    assert library == [] and page.errors == []
