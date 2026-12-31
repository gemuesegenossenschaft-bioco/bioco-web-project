"""#234 trial request: saved Divi starter layout, real controls and browser submission.

Keep/Replace/Remove map: tests/README.md. The layout goes through the WordPress
serializer and parser, then the actual PHP parts and scripts render it. Network,
CAPTCHA and records are local. Editing in licensed Divi remains a hosted check.
"""
import json
import re
import subprocess
from pathlib import Path

import pytest

from test_wordpress_divi_block_serialization import WP_SERIALIZER_STUB

ROOT = Path(__file__).resolve().parents[1]
CORE = ROOT / 'wordpress/web/app/mu-plugins/bioco-core'
ORIGIN = 'https://trial-form.test'

PHP = r'''
error_reporting(E_ALL);
set_error_handler(function($severity,$message) {throw new ErrorException($message,0,$severity);});
define('ABSPATH', __DIR__);
$scenario = json_decode(stream_get_contents(STDIN), true);
$posts=[]; $deleted=[]; $terms=[];
function add_action(...$args) {}
function wp_unique_id($prefix) {static $n=0; return $prefix.++$n;}
function wp_json_encode($v,$flags=0) {return json_encode($v,$flags);}
// Like WordPress: existing entities are not encoded a second time.
function esc_attr($v) {return htmlspecialchars((string)$v,ENT_QUOTES,'UTF-8',false);}
function esc_html($v) {return esc_attr($v);}
function wp_kses_post($v) {return $v;}
function wp_slash($v) {return $v;}
function wp_date($format) {return '2026-12-30';}
function rest_url($path) {return 'https://trial-form.test/wp-json/'.$path;}
function home_url($path) {return 'https://trial-form.test'.$path;}
function get_queried_object_id() {return 7;}
function wp_enqueue_script(...$args) {} function wp_enqueue_style(...$args) {}
function bioco_forms_turnstile_config() {return ['configured'=>true,'site_key'=>'fixture-key'];}
function get_option($key,$default=false) {return $default;}
// Depot records as WordPress stores them: `&` as an entity, plus one internal record and one draft.
function depot_records() {
    $records=[]; $id=100;
    foreach ($GLOBALS['scenario']['depots'] as $name) $records[]=(object)['ID'=>$id++,'post_title'=>str_replace('&','&amp;',$name),'post_status'=>'publish'];
    return [...$records,(object)['ID'=>1,'post_title'=>'Internes Depot','post_status'=>'publish'],(object)['ID'=>2,'post_title'=>'Entwurf','post_status'=>'draft']];
}
function metadata_exists($type,$id,$key) {return $id===1 && $key==='depot_public';}
function get_post_meta($id,$key,$single) {return '';}
function current_user_can($cap) {return $GLOBALS['scenario']['admin'] ?? true;}
function post_type_exists($type) {return true;} function taxonomy_exists($type) {return true;}
function get_post_stati() {return ['publish','draft','trash'];}
function get_posts($args) {
    if ($args['post_type']==='bioco_depot') return array_values(array_filter(depot_records(),fn($p)=>in_array($p->post_status,(array)$args['post_status'],true)));
    return array_values(array_filter($GLOBALS['posts'],fn($p)=>$p->post_type===$args['post_type']&&$p->post_name===$args['name']));}
function wp_insert_post($data,$error=false) {$id=count($GLOBALS['posts'])+1;$GLOBALS['posts'][$id]=(object)(['ID'=>$id]+$data);return $id;}
class WP_Error {function get_error_message() {return 'term failure';}}
function is_wp_error($v) {return $v instanceof WP_Error;}
function wp_set_object_terms($id,$names,$taxonomy) {if($GLOBALS['scenario']['term_failure'] ?? false)return new WP_Error; $GLOBALS['terms'][$id]=[$taxonomy,$names];return [1];}
function wp_delete_post($id,$force) {$GLOBALS['deleted'][]=$id;unset($GLOBALS['posts'][$id]);}
require 'tests/fixtures/wp-block-parser/class-wp-block-parser.php';
function parse_blocks($v) {return (new WP_Block_Parser())->parse($v);}
WP_SERIALIZER
$plugins='wordpress/web/app/mu-plugins/';
require $plugins.'bioco-content/catalog.php';
require $plugins.'bioco-core/includes/native-form-composition.php';
require $plugins.'bioco-core/includes/native-form-templates.php';
require $plugins.'bioco-core/includes/record-library.php';
require $plugins.'bioco-import/includes/form-adoption.php';
require $plugins.'bioco-import/includes/trial-request-layout.php';
function render(array $blocks,string $mode): string {
    $html='';
    foreach ($blocks as $block) {
        $attrs=$block['attrs']; $name=$block['blockName'];
        $class=$attrs['module']['advanced']['htmlAttributes']['desktop']['value']['class'] ?? '';
        $value=fn($key)=>$attrs[$key]['innerContent']['desktop']['value'] ?? '';
        if ($name==='divi/heading') $html.='<h2>'.$value('title').'</h2>';
        elseif ($name==='divi/text') $html.='<div>'.$value('content').'</div>';
        elseif (str_starts_with($name,'bioco-divi/')) $html.=bioco_form_render_part(substr($name,11),bioco_form_part_values($attrs),$mode);
        else $html.='<div class="'.$name[5].' '.$class.'">'.render($block['innerBlocks'],$mode).'</div>';
    }
    return $html;
}
$steps=[];
foreach ($scenario['import'] ?? [] as $apply) {
    try {$steps[]=bioco_import_trial_request_layout($apply);} catch (RuntimeException $error) {$steps[]=['error'=>$error->getMessage()];}
}
$blocks=parse_blocks(bioco_trial_request_layout_definition()['content']);
echo json_encode(['blocks'=>$blocks,'public'=>render($blocks,'public'),'inert'=>render($blocks,'inert'),
    'renamed'=>bioco_form_render_part('form-field',['field'=>'trial-request.depot','label'=>'Depot','placeholder'=>'Bitte wählen','default_value'=>'Umbenannt','exact_options'=>'on','options'=>[['value'=>'Veraltet','label'=>'Veraltet']]],'public'),
    'preselected'=>bioco_form_render_part('form-field',['field'=>'trial-request.depot','label'=>'Depot','default_value'=>'Baden','choice_layout'=>'radio'],'public'),
    'steps'=>$steps,'posts'=>array_values($posts),'terms'=>$terms,'deleted'=>$deleted]);
'''


def run(**scenario):
    result = subprocess.run(['php', '-r', PHP.replace('WP_SERIALIZER', WP_SERIALIZER_STUB)], cwd=ROOT, text=True,
                            capture_output=True, input=json.dumps({'depots': ['Baden', 'Müller & Co', 'Brugg "Süd"'], **scenario}))
    assert result.returncode == 0 and not result.stderr, result.stdout + result.stderr
    return json.loads(result.stdout)


@pytest.fixture(scope='module')
def rendered():
    return run()


def walk(nodes):
    for node in nodes:
        yield node
        yield from walk(node['innerBlocks'])


def saved(node, key):
    return node['attrs'].get(key, {}).get('innerContent', {}).get('desktop', {}).get('value')


def test_starter_is_editable_divi_content_with_every_field(rendered):
    nodes = list(walk(rendered['blocks']))
    assert {n['blockName'] for n in nodes} == {'divi/section', 'divi/row', 'divi/column', 'divi/heading', 'divi/text',
        'bioco-divi/form-controller', 'bioco-divi/form-field', 'bioco-divi/form-action'}
    fields = {saved(n, 'field'): saved(n, 'label') for n in nodes if n['blockName'] == 'bioco-divi/form-field'}
    assert list(fields) == ['trial-request.' + name for name in
                            ('name', 'email', 'phone', 'depot', 'start_date', 'notes', 'privacy_accept')]
    assert all(fields.values())
    # Depot names come from the records on every request, never from the saved page.
    assert 'Baden' not in json.dumps(rendered['blocks'])


def test_copy_promises_nothing(rendered):
    text = re.sub(r'<[^>]+>', ' ', rendered['inert'])
    assert 'unverbindliche Anfrage' in text and 'keine Zusage' in text
    assert not re.search(r'CHF|Franken|\bMonate?\b|verlänger|kündig|\bSie\b|\bIhre?\b|ß', text.replace('Sie ist bei uns', ''))
    assert not re.search(r'\d', text)


def test_editor_preview_has_no_endpoint_or_captcha(rendered):
    assert 'wp-json' not in rendered['inert'] and 'fixture-key' not in rendered['inert']


def test_depot_choice_uses_current_names_and_ignores_saved_options(rendered):
    options = re.findall(r'<option value="([^"]*)"( selected)?>([^<]*)</option>', rendered['renamed'])
    assert options == [('', '', 'Bitte wählen'), ('Baden', '', 'Baden'), ('Müller &amp; Co', '', 'Müller &amp; Co'),
                       ('Brugg &quot;Süd&quot;', '', 'Brugg &quot;Süd&quot;')]
    assert '<option value="Baden" selected>' in rendered['preselected']


def test_without_depots_the_public_form_stays_closed_but_editable():
    result = run(depots=[])
    assert 'trial-request.depot' not in re.sub(r'data-bioco-instance-config="[^"]*"', '', result['public'])
    assert 'data-bioco-field="trial-request.depot"' in result['inert']


def test_library_command_previews_creates_once_and_preserves_edits():
    result = run(**{'import': [False, True, True]})
    assert [step['action'] for step in result['steps']] == ['would-create', 'created', 'preserve-existing']
    post, = result['posts']
    assert post['post_type'] == 'et_pb_layout' and post['post_name'] == 'bioco-record-trial-request'
    assert post['post_title'] == 'BIOCO Probeabo-Anfrage'
    assert list(result['terms'].values()) == [['layout_type', ['layout']]]


def test_library_command_needs_an_administrator_and_leaves_no_partial_layout():
    assert 'error' in run(**{'import': [True]}, admin=False)['steps'][0]
    failed = run(**{'import': [True]}, term_failure=True)
    assert 'error' in failed['steps'][0] and failed['posts'] == [] and failed['deleted'] == [1]


@pytest.fixture(scope='module')
def browser():
    from playwright.sync_api import sync_playwright
    with sync_playwright() as p:
        instance = p.chromium.launch()
        yield instance
        instance.close()


def open_page(browser, html, width=1280, pages={}):
    context = browser.new_context(viewport={'width': width, 'height': 900})
    context.add_init_script('''window.traffic=[];window.answers=[];window.turnstile={
        render:(el,options)=>{window.captcha=options;options.callback('fixture-token');return 1;},
        reset:()=>window.captcha.callback('retry-token')};''')
    page = context.new_page()
    scripts = {'/runtime.js': CORE / 'assets/bioco-forms-lifecycle.js', '/native.js': CORE / 'form-composition/view.js'}
    document = ('<!doctype html><html lang="de"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width"><style>'
                + (CORE / 'form-composition/style.css').read_text() + '</style></head><body><!--content-->'
                + '<script src="/runtime.js"></script><script src="/native.js"></script></body></html>')

    def route(request):
        path = request.request.url.removeprefix(ORIGIN)
        if path.split('?')[0] == '/':
            # Tests may replace the page content between two visits.
            content = pages.get(path, html)
            request.fulfill(status=200, content_type='text/html', body=document.replace('<!--content-->', content))
        elif path in scripts:
            request.fulfill(status=200, content_type='text/javascript', body=scripts[path].read_text())
        elif path == '/wp-json/bioco/v1/trial-request':
            page.evaluate('(payload)=>window.traffic.push(payload)', request.request.post_data_json)
            answer = page.evaluate('window.answers.shift()||{status:200,body:{success:true,receipt:"probeabo-x"}}')
            request.fulfill(status=answer['status'], content_type='application/json', body=json.dumps(answer['body']))
        else:
            request.abort()
    context.route('**/*', route)
    page.goto(ORIGIN + '/')
    return page, context


def fill(page, form=None):
    page = form or page.locator('.bioco-form-scope').first
    page.get_by_label('Name *').fill('Test Person')
    page.get_by_label('E-Mail *').fill('test@example.test')
    page.get_by_label('Telefon *').fill('056 123 45 67')
    page.get_by_label('Gewünschtes Depot *').select_option('Müller & Co')
    page.get_by_label('Gewünschter Start *').fill('2027-03-01')
    page.get_by_label('Bemerkungen').fill('Gerne ab März')
    page.get_by_label('Datenschutz').check()


@pytest.mark.parametrize('width', [390, 1280])
def test_visitor_sends_a_request_retries_safely_and_sees_no_promise(browser, rendered, width):
    page, context = open_page(browser, rendered['public'], width)
    try:
        button = page.get_by_role('button', name='Unverbindlich anfragen')
        button.click()
        assert page.evaluate('window.traffic.length') == 0
        fill(page)
        page.evaluate('window.answers.push({status:400,body:{success:false,error:"Bitte prüfen",fieldErrors:{depot:"Depot fehlt"}}})')
        button.click()
        page.wait_for_function('window.traffic.length===1 && !document.querySelector("[type=submit]").disabled')
        assert page.get_by_text('Bitte prüfen').is_visible() and page.get_by_text('Depot fehlt').is_visible()
        assert page.get_by_label('Gewünschtes Depot *').input_value() == 'Müller & Co'
        button.click()
        page.wait_for_function('document.querySelector(".bioco-form-scope").dataset.biocoFormState==="success"')
        first, second = page.evaluate('window.traffic')
        assert re.fullmatch('[a-f0-9]{32}', first['submissionId'])
        assert {k: v for k, v in first.items() if k != 'captchaToken'} == {k: v for k, v in second.items() if k != 'captchaToken'}
        assert first == {'submissionId': first['submissionId'], 'name': 'Test Person', 'email': 'test@example.test',
                         'phone': '056 123 45 67', 'depot': 'Müller & Co', 'start_date': '2027-03-01',
                         'notes': 'Gerne ab März', 'privacy_accept': True, 'captchaToken': 'fixture-token'}
        assert page.get_by_text('keine Zusage').is_visible() and button.is_hidden()
        assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
    finally:
        context.close()


def test_browser_submits_exactly_the_record_names(browser):
    names = ['A & B', 'A &amp; B', '&#65;', '&#x41;', '&lt;b&gt;', '<b>', '"Süd" \'West\'', '&eacute;']
    page, context = open_page(browser, run(depots=names)['public'])
    try:
        options = page.get_by_label('Gewünschtes Depot *').locator('option')
        assert options.evaluate_all('(all)=>all.map(o=>o.value)') == ['', *names]
        assert options.evaluate_all('(all)=>all.map(o=>o.textContent)') == ['Bitte wählen', *names]
    finally:
        context.close()


@pytest.mark.parametrize('native_error_row', [True, False])
def test_changed_retry_of_a_stored_request_names_the_next_step(browser, rendered, native_error_row):
    markup = rendered['public']
    if not native_error_row:
        markup = markup.replace('bioco-form-state-error', 'removed-by-editor')
    page, context = open_page(browser, markup)
    try:
        fill(page)
        conflict = {'status': 400, 'body': {'success': False, 'error': 'Allgemeiner Fehler', 'conflict': True, 'fieldErrors': {'submissionId': 'Allgemeiner Fehler'}}}
        page.evaluate('(answer)=>window.answers.push(answer)', conflict)
        page.get_by_role('button', name='Unverbindlich anfragen').click()
        page.wait_for_function('document.querySelector(".bioco-form-scope").dataset.biocoFormState==="error"')
        shown = page.locator('.bioco-form-state-error' if native_error_row else '.form-message')
        assert shown.is_visible() and 'bereits erhalten' in shown.inner_text() and 'info@bioco.ch' in shown.inner_text()
        assert page.get_by_text('Allgemeiner Fehler').count() == 0
        # Another attempt keeps the identity, so it cannot create a second request.
        page.get_by_role('button', name='Unverbindlich anfragen').click()
        page.wait_for_function('window.traffic.length===2')
        assert page.evaluate('window.traffic[0].submissionId===window.traffic[1].submissionId')
    finally:
        context.close()


def send(page, count, state):
    page.get_by_role('button', name='Unverbindlich anfragen').first.click()
    page.wait_for_function('([count,state])=>window.traffic.length===count && document.querySelector(".bioco-form-scope").dataset.biocoFormState===state', arg=[count, state])
    return page.evaluate('window.traffic.at(-1).submissionId')


def test_reload_after_a_lost_answer_keeps_the_identity_until_success(browser, rendered):
    page, context = open_page(browser, rendered['public'] * 2)
    try:
        fill(page)
        page.evaluate('window.answers.push({status:502,body:{success:false}})')
        first = send(page, 1, 'error')
        page.reload()
        fill(page)
        # Only the form that was sent keeps its identity.
        ids = page.locator('[name="submissionId"]').evaluate_all('(all)=>all.map(e=>e.value)')
        assert ids[0] == first and ids[1] != first
        assert send(page, 1, 'success') == first
        page.reload()
        assert page.locator('[name="submissionId"]').first.input_value() not in ('', first)
        # Nothing personal is kept in the browser.
        stored = page.evaluate('JSON.stringify(sessionStorage)')
        assert first not in stored and 'Test' not in stored and '056' not in stored
    finally:
        context.close()


@pytest.mark.parametrize('before,after', [('', 'other'), ('other', '')])
def test_reload_keeps_the_identity_when_another_form_is_added_or_removed(browser, rendered, before, after):
    other = {'': '', 'other': '<div class="bioco-form-scope"><form data-native-controller data-form="contact"></form></div>'}
    pages = {'/': other[before] + rendered['public']}
    page, context = open_page(browser, '', pages=pages)
    form = page.locator('.bioco-form-scope:has([data-form="trial-request"])')
    try:
        fill(page, form)
        page.evaluate('window.answers.push({status:502,body:{success:false}})')
        form.get_by_role('button', name='Unverbindlich anfragen').click()
        page.wait_for_function('window.traffic.length===1')
        first = page.evaluate('window.traffic[0].submissionId')
        pages['/'] = other[after] + rendered['public']
        page.reload()
        fill(page, form)
        form.get_by_role('button', name='Unverbindlich anfragen').click()
        page.wait_for_function('window.traffic.length===1')
        assert page.evaluate('window.traffic[0].submissionId') == first
    finally:
        context.close()


def test_pages_with_the_same_path_do_not_share_an_identity(browser, rendered):
    assert rendered['public'].count('data-bioco-page="7"') == 1
    pages = {'/?page_id=7': rendered['public'], '/?page_id=8': rendered['public'].replace('data-bioco-page="7"', 'data-bioco-page="8"')}
    page, context = open_page(browser, '', pages=pages)
    try:
        page.goto(ORIGIN + '/?page_id=7')
        fill(page)
        page.evaluate('window.answers.push({status:502,body:{success:false}})')
        first = send(page, 1, 'error')
        page.goto(ORIGIN + '/?page_id=8')
        fill(page)
        assert send(page, 1, 'success') != first
        page.goto(ORIGIN + '/?page_id=7')
        fill(page)
        assert send(page, 1, 'success') == first
    finally:
        context.close()


def test_reload_after_a_conflict_starts_a_new_request(browser, rendered):
    page, context = open_page(browser, rendered['public'])
    try:
        fill(page)
        page.evaluate("window.answers.push({status:400,body:{success:false,conflict:true,fieldErrors:{submissionId:'x'}}})")
        first = send(page, 1, 'error')
        page.reload()
        assert page.locator('[name="submissionId"]').input_value() not in ('', first)
    finally:
        context.close()


@pytest.mark.parametrize('storage', [
    'Object.defineProperty(window,"sessionStorage",{get(){throw new Error("blocked");}});',
    'Storage.prototype.setItem=()=>{throw new Error("full");};',
    'Storage.prototype.setItem=()=>{};',
    'Storage.prototype.getItem=()=>"kaputt";',
], ids=['blocked', 'full', 'ignored', 'damaged'])
def test_reload_is_safe_without_usable_browser_storage(browser, rendered, storage):
    page, context = open_page(browser, rendered['public'])
    try:
        context.add_init_script(storage)
        page.reload()
        page.evaluate('history.replaceState({other:1},"")')
        fill(page)
        page.evaluate('window.answers.push({status:502,body:{success:false}})')
        first = send(page, 1, 'error')
        assert re.fullmatch('[a-f0-9]{32}', first)
        # A second lost answer must not drop the identity again.
        page.evaluate('window.answers.push({status:502,body:{success:false}})')
        page.get_by_role('button', name='Unverbindlich anfragen').click()
        page.wait_for_function('window.traffic.length===2 && document.querySelector(".bioco-form-scope").dataset.biocoFormState==="error"')
        page.reload()
        fill(page)
        assert send(page, 1, 'success') == first
        # Other scripts keep their state, the id itself is gone.
        state = page.evaluate('history.state')
        assert state['other'] == 1 and first not in json.dumps(state)
        page.reload()
        assert page.locator('[name="submissionId"]').input_value() not in ('', first)
    finally:
        context.close()


@pytest.mark.parametrize('fault', [
    'Object.defineProperty(window,"sessionStorage",{get(){throw new Error("blocked");}});',
    'Storage.prototype.getItem=()=>"d".repeat(32);',
], ids=['blocked later', 'other id'])
def test_the_history_entry_decides_when_the_storage_changes_before_the_reload(browser, rendered, fault):
    page, context = open_page(browser, rendered['public'])
    try:
        fill(page)
        page.evaluate('window.answers.push({status:502,body:{success:false}})')
        first = send(page, 1, 'error')
        context.add_init_script(fault)
        page.reload()
        fill(page)
        assert send(page, 1, 'success') == first
    finally:
        context.close()


@pytest.mark.parametrize('revisit', ['/?again', '/'])
@pytest.mark.parametrize('older', ['success', 'conflict', 'pending', 'none'])
def test_the_latest_request_in_the_tab_wins_over_an_older_history_entry(browser, rendered, older, revisit):
    answers = {'success': '{status:200,body:{success:true,receipt:"x"}}', 'conflict': '{status:400,body:{success:false,conflict:true}}',
               'pending': '{status:502,body:{success:false}}'}
    page, context = open_page(browser, '', pages={'/': rendered['public'], '/?again': rendered['public']})
    try:
        fill(page)
        first = None
        if older != 'none':
            page.evaluate('window.answers.push(' + answers[older] + ')')
            first = send(page, 1, 'success' if older == 'success' else 'error')
        # Another page in between makes the same URL a new history entry as well.
        page.goto(ORIGIN + '/?between')
        page.goto(ORIGIN + revisit)
        fill(page)
        page.evaluate('window.answers.push(' + answers['pending'] + ')')
        second = send(page, 1, 'error')
        # An unanswered request is still the same request on the next visit.
        assert (second == first) is (older == 'pending')
        # Back to the very first entry.
        page.evaluate('history.go(-2)')
        page.wait_for_function('location.search==="" && document.querySelector("[name=submissionId]")')
        page.reload()
        fill(page)
        assert send(page, 1, 'success') == second
    finally:
        context.close()


def test_a_new_request_replaces_an_older_unanswered_one_in_the_history(browser, rendered):
    page, context = open_page(browser, '', pages={'/': rendered['public'], '/?again': rendered['public']})
    try:
        fill(page)
        page.evaluate('window.answers.push({status:502,body:{success:false}})')
        first = send(page, 1, 'error')
        page.goto(ORIGIN + '/?again')
        fill(page)
        # The retry gets its answer, then the same tab sends another request that stays unanswered.
        assert send(page, 1, 'success') == first
        page.reload()
        fill(page)
        page.evaluate('window.answers.push({status:502,body:{success:false}})')
        second = send(page, 1, 'error')
        assert second != first
        page.go_back()
        page.reload()
        fill(page)
        assert send(page, 1, 'success') == second
    finally:
        context.close()


# Without storage, another visit leaves no trace on this page.
@pytest.mark.parametrize('later,blocked', [('pending', False), ('answered', False), ('none', False), ('none', True)])
@pytest.mark.parametrize('own', ['unused', 'pending', 'conflict'])
def test_a_page_restored_by_back_or_forward_takes_over_the_latest_request(browser, rendered, own, later, blocked):
    page, context = open_page(browser, rendered['public'])
    try:
        if blocked:
            context.add_init_script('Object.defineProperty(window,"sessionStorage",{get(){throw new Error("blocked");}});')
            page.reload()
        fill(page)
        identity = page.locator('[name="submissionId"]')
        first = identity.input_value()
        if own != 'unused':
            page.evaluate('window.answers.push(' + ('{status:502,body:{success:false}}' if own == 'pending' else '{status:400,body:{success:false,conflict:true}}') + ')')
            send(page, 1, 'error')
        # Playwright disables the real cache for intercepted pages, so the test plays the other visit and the event.
        other = 'e' * 32
        if later != 'none':
            page.evaluate('''(id)=>{const form=document.querySelector('form[data-form="trial-request"]');
                sessionStorage.setItem('bioco-form-pending:'+location.pathname+':'+form.dataset.biocoPage+':0',(Date.now()+1000)+':'+id);}''', other if later == 'pending' else '')
        page.evaluate("window.dispatchEvent(new PageTransitionEvent('pageshow',{persisted:false}))")
        assert identity.input_value() == first
        page.evaluate("window.dispatchEvent(new PageTransitionEvent('pageshow',{persisted:true}))")
        now = identity.input_value()
        assert re.fullmatch('[a-f0-9]{32}', now)
        # A form that was already sent repeats its own request; only an unused one takes over.
        assert now == (other if own == 'unused' and later == 'pending' else first)
        assert send(page, 1 if own == 'unused' else 2, 'success') == now
    finally:
        context.close()


@pytest.mark.parametrize('answer', ['{status:200,body:{success:true,receipt:"x"}}', '{status:400,body:{success:false,conflict:true}}'])
@pytest.mark.parametrize('fault', ['()=>{}', '()=>{throw new Error("blocked");}'])
def test_an_answered_request_ends_even_if_the_storage_cannot_forget_it(browser, rendered, answer, fault):
    page, context = open_page(browser, rendered['public'])
    try:
        context.add_init_script('Storage.prototype.removeItem=' + fault)
        page.reload()
        fill(page)
        page.evaluate('window.answers.push(' + answer + ')')
        first = send(page, 1, 'success' if '200' in answer else 'error')
        page.reload()
        assert page.locator('[name="submissionId"]').input_value() not in ('', first)
    finally:
        context.close()


def test_the_request_is_sent_even_if_the_browser_can_remember_nothing(browser, rendered):
    page, context = open_page(browser, rendered['public'])
    try:
        context.add_init_script('Object.defineProperty(window,"sessionStorage",{get(){throw new Error("blocked");}});'
                                'History.prototype.replaceState=()=>{throw new DOMException("limit","SecurityError");};')
        page.reload()
        fill(page)
        page.evaluate('window.answers.push({status:502,body:{success:false}})')
        first = send(page, 1, 'error')
        page.get_by_role('button', name='Unverbindlich anfragen').click()
        page.wait_for_function('window.traffic.length===2 && document.querySelector(".bioco-form-scope").dataset.biocoFormState==="success"')
        assert page.evaluate('window.traffic[1].submissionId') == first
    finally:
        context.close()


def test_retry_on_a_later_day_reaches_the_server_with_the_original_date(browser, rendered):
    later = rendered['public'].replace('min="2026-12-30"', 'min="2027-03-02"')
    assert later != rendered['public']
    pages = {'/': rendered['public']}
    page, context = open_page(browser, '', pages=pages)
    try:
        fill(page)
        page.evaluate('window.answers.push({status:502,body:{success:false}})')
        first = send(page, 1, 'error')
        pages['/'] = later
        page.reload()
        fill(page)
        assert send(page, 1, 'success') == first
        # A fresh request still refuses a past date in the browser.
        page.reload()
        fill(page)
        page.get_by_role('button', name='Unverbindlich anfragen').click()
        assert page.evaluate('document.querySelector("[type=date]").validity.rangeUnderflow') is True
        page.wait_for_timeout(200)
        assert page.evaluate('window.traffic.length') == 0
    finally:
        context.close()


def test_conflict_text_is_a_saved_divi_field(rendered):
    controller, = [n for n in walk(rendered['blocks']) if n['blockName'] == 'bioco-divi/form-controller']
    assert 'bereits erhalten' in saved(controller, 'conflict_error')
    module = json.loads((CORE / 'form-composition/form-controller/module.json').read_text())
    assert module['attributes']['conflict_error']['settings']['innerContent']['item']['component']['name'] == 'divi/textarea'


@pytest.mark.parametrize('row', ['with details', 'without details', 'empty', 'none', 'hidden details', 'hidden wrapper', 'details in success', 'details in pending'])
def test_conflict_text_is_visible_with_every_error_row(browser, rendered, row):
    page, context = open_page(browser, rendered['public'])
    try:
        page.evaluate('''(row)=>{const el=document.querySelector('.bioco-form-state-error');
            if (row==='none') el.remove();
            if (row==='without details') el.innerHTML='<p>Bitte versuche es erneut</p>';
            if (row==='empty') el.innerHTML='';
            const detail=document.querySelector('[data-bioco-form-error-detail]');
            if (row==='hidden details') detail.style.display='none';
            if (row==='hidden wrapper') detail.parentNode.style.display='none';
            if (row.startsWith('details in')) {
                const other=document.createElement('div'); other.className='bioco-form-state-'+row.split(' ')[2]; other.hidden=true;
                el.after(other); other.append(detail);}}''', row)
        fill(page)
        page.evaluate('window.answers.push({status:400,body:{success:false,error:"Allgemein",conflict:true}})')
        send(page, 1, 'error')
        assert page.get_by_text('bereits erhalten').filter(visible=True).count() == 1
    finally:
        context.close()


def test_two_copies_use_separate_identities_and_past_dates_are_refused(browser, rendered):
    page, context = open_page(browser, rendered['public'] + run()['public'].replace('bioco-native-', 'second-native-'))
    try:
        ids = page.locator('[name="submissionId"]').evaluate_all('(all)=>all.map(e=>e.value)')
        assert len(ids) == len(set(ids)) == 2 and all(ids)
        date = page.get_by_label('Gewünschter Start *').first
        date.fill('2026-12-29')
        assert date.evaluate('(e)=>e.validity.rangeUnderflow')
        date.fill('2026-12-30')
        assert date.evaluate('(e)=>e.validity.valid')
    finally:
        context.close()


def test_form_without_depot_records_cannot_be_submitted(browser):
    page, context = open_page(browser, run(depots=[])['public'])
    try:
        assert page.locator('[type="submit"]').is_disabled()
        assert page.get_by_label('Name *').is_disabled()
    finally:
        context.close()
