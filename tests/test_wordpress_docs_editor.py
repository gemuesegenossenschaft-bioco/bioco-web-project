"""An account with the lowest role works in the real block editor, in Chromium (#355)."""
import pytest

from wordpress_docs_site import PASSWORD, create, docs_site, unavailable

site = pytest.fixture(scope='module')(docs_site)


@pytest.fixture
def page(site):
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        unavailable('Playwright with Chromium is required')
    with sync_playwright() as runtime:
        browser = runtime.chromium.launch()
        page = browser.new_page(viewport={'width': 1400, 'height': 1000})
        page.set_default_timeout(30_000)
        page.errors = []
        page.on('pageerror', lambda error: page.errors.append(str(error)))
        page.on('response', lambda response: response.status >= 500 and page.errors.append(f'{response.status} {response.url}'))
        yield page
        browser.close()


def login(page, site, target):
    """Follow the real redirect from the documentation to the login and back."""
    page.goto(site.base + target)
    page.fill('#user_login', 'subscriber')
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
