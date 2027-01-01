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

from test_wordpress_trial_request import submit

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


def open_page(browser, html, width=1280):
    context = browser.new_context(viewport={'width': width, 'height': 900})
    context.add_init_script('''window.traffic=[];window.answers=[];window.turnstile={
        render:(el,options)=>{window.captcha=options;options.callback('fixture-token');return 1;},
        reset:()=>window.captcha.callback('retry-token')};''')
    page = context.new_page()
    scripts = {'/runtime.js': CORE / 'assets/bioco-forms-lifecycle.js', '/native.js': CORE / 'form-composition/view.js'}
    document = ('<!doctype html><html lang="de"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width"><style>'
                + (CORE / 'form-composition/style.css').read_text() + '</style></head><body>' + html
                + '<script src="/runtime.js"></script><script src="/native.js"></script></body></html>')

    def route(request):
        path = request.request.url.removeprefix(ORIGIN)
        if path == '/':
            request.fulfill(status=200, content_type='text/html', body=document)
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


def fill(page):
    page = page.locator('.bioco-form-scope').first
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
        shown = page.locator('.form-message')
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


def test_one_identity_per_page_view_and_nothing_kept_in_the_browser(browser, rendered):
    page, context = open_page(browser, rendered['public'])
    try:
        fill(page)
        page.evaluate('window.answers.push({status:502,body:{success:false}},{status:502,body:{success:false}})')
        first = send(page, 1, 'error')
        button = page.get_by_role('button', name='Unverbindlich anfragen')
        button.click()
        page.wait_for_function('window.traffic.length===2 && !document.querySelector("[type=submit]").disabled')
        assert page.evaluate('window.traffic[1].submissionId') == first
        lost = page.evaluate('window.traffic[0]')
        assert page.evaluate('[sessionStorage.length,localStorage.length,history.state]') == [0, 0, None]
        # Another page view is another request for the browser; the server recognizes the same details.
        page.reload()
        fill(page)
        second = send(page, 1, 'success')
        repeated = page.evaluate('window.traffic[0]')
        assert second != first
        result = submit(*[dict(payload, captchaToken='valid-token') for payload in (lost, repeated)])
        assert [r['status'] for r in result['responses']] == [200, 200]
        assert result['responses'][1]['data'] == dict(result['responses'][0]['data'], duplicate=True)
        assert len([r for r in result['records'].values() if 'data' in r]) == len(result['mails']) == 1
    finally:
        context.close()


def test_conflict_text_is_a_saved_divi_field(rendered):
    controller, = [n for n in walk(rendered['blocks']) if n['blockName'] == 'bioco-divi/form-controller']
    assert 'bereits erhalten' in saved(controller, 'conflict_error')
    module = json.loads((CORE / 'form-composition/form-controller/module.json').read_text())
    assert module['attributes']['conflict_error']['settings']['innerContent']['item']['component']['name'] == 'divi/textarea'


@pytest.mark.parametrize('answer,state', [('{status:400,body:{success:false,error:"Allgemein",conflict:true}}', 'error'),
                                          ('{status:200,body:{success:true,receipt:"x",duplicate:true}}', 'success')])
@pytest.mark.parametrize('layout', ['starter', 'in field row', 'in field column', 'in error row', 'no rows', 'hidden', 'visibility', 'opacity', 'other text'])
def test_already_received_always_appears_in_the_status_area(browser, rendered, answer, state, layout):
    # Divi lets editors move the connection, so this happens before the form scripts run.
    move = '''<script>{const box=document.querySelector('.bioco-native-controller'),row=document.querySelector('.bioco-form-%s');
        const column=document.createElement('div'); row.prepend(column); (%s?column:row).prepend(box);}</script>'''
    target = {'in field row': ('fields', 'false'), 'in field column': ('fields', 'true'), 'in error row': ('state-error', 'false')}.get(layout)
    page, context = open_page(browser, rendered['public'] + (move % target if target else ''))
    try:
        page.evaluate('''(layout)=>document.querySelectorAll('.bioco-form-state-error,.bioco-form-state-success').forEach((row)=>{
            if (layout==='no rows') row.remove();
            if (layout==='hidden') row.style.setProperty('display','none','important');
            if (layout==='visibility') row.style.visibility='hidden';
            if (layout==='opacity') row.style.opacity='0';
            if (layout==='other text') row.innerHTML='<p>Eigener Text</p>';})''', layout)
        fill(page)
        # An earlier error must not leave its look behind.
        page.evaluate('window.answers.push({status:502,body:{success:false,error:"Störung"}},' + answer + ')')
        send(page, 1, 'error')
        page.get_by_role('button', name='Unverbindlich anfragen').click()
        page.wait_for_function('(state)=>window.traffic.length===2 && document.querySelector(".bioco-form-scope").dataset.biocoFormState===state && !document.querySelector(".form-message").hidden', arg=state)
        status = page.get_by_role('status')
        assert status.is_visible() and 'bereits erhalten' in status.inner_text()
        assert ('form-error' in status.get_attribute('class')) is (state == 'error')
        assert page.get_by_text('bereits erhalten').filter(visible=True).count() == 1
        assert page.get_by_text('Eigener Text').filter(visible=True).count() == 0
        assert page.get_by_role('button', name='Unverbindlich anfragen').is_visible() is (state == 'error')
    finally:
        context.close()


@pytest.mark.parametrize('row', ['fields', 'state-error', 'state-success'])
def test_captcha_is_reachable_wherever_the_connection_is_saved(browser, rendered, row):
    move = '''<script>document.querySelector('.bioco-form-%s').prepend(document.querySelector('.bioco-native-controller'));
        document.querySelector('[data-form-captcha]').textContent='Sicherheitsprüfung';</script>''' % row
    page, context = open_page(browser, rendered['public'] + move)
    try:
        assert page.get_by_text('Sicherheitsprüfung').is_visible()
        # A place among the visible fields is the editor's choice.
        assert page.locator('.bioco-form-fields [data-form-captcha]').count() == (row == 'fields')
        fill(page)
        send(page, 1, 'success')
    finally:
        context.close()


HEADER = '<style>body{padding:0 0 1200px}#head{position:sticky;top:0;height:110px;z-index:100;background:#fff}</style><div id="head">Kopf</div><div style="height:700px"></div>'
CONFLICT = '{status:400,body:{success:false,error:"Allgemein",conflict:true}}'
DUPLICATE = '{status:200,body:{success:true,receipt:"x",duplicate:true}}'
SUCCESS = '{status:200,body:{success:true,receipt:"x"}}'


def on_screen(page, text):
    """Whole text inside the viewport and not covered by anything, such as the sticky header."""
    return page.get_by_text(text).filter(visible=True).first.evaluate('''(node)=>{const r=node.getBoundingClientRect();
        return r.height>0 && r.top>=0 && r.bottom<=innerHeight && [r.top+1,r.bottom-1].every((y)=>{
            const hit=document.elementFromPoint(r.left+r.width/2,y); return node.contains(hit)||hit.contains(node)&&hit!==document.body;});}''')


@pytest.mark.parametrize('width', [390, 1280])
@pytest.mark.parametrize('rows', ['starter', 'no rows'])
@pytest.mark.parametrize('answer,state,text', [(CONFLICT, 'error', 'bereits erhalten'), (DUPLICATE, 'success', 'bereits erhalten'),
                                               (SUCCESS, 'success', 'Danke für deine Anfrage')])
def test_outcome_is_scrolled_into_view_and_focused(browser, rendered, width, rows, answer, state, text):
    markup = rendered['public'] if rows == 'starter' else re.sub('bioco-form-state-(error|success)', 'removed', rendered['public'])
    if rows == 'no rows':
        markup += '<style>.removed{display:none}</style>'
    page, context = open_page(browser, HEADER + markup, width)
    try:
        page.set_viewport_size({'width': width, 'height': 500})
        assert page.evaluate('scrollY') == 0  # Loading alone never moves the page or the focus.
        fill(page)
        page.evaluate('window.answers.push(' + answer + ')')
        send(page, 1, state)
        page.wait_for_function('document.activeElement.tabIndex===-1 && document.activeElement!==document.body')
        assert on_screen(page, text)
        assert text in page.evaluate('document.activeElement.textContent')
        status = page.locator('.form-message')
        assert [status.get_attribute(name) for name in ("role", "aria-live")] == ['status', 'polite']
    finally:
        context.close()


@pytest.mark.parametrize('width,height', [(390, 500), (1000, 500)])
@pytest.mark.parametrize('place', ['below', 'above'])
@pytest.mark.parametrize('kind', ['rejected', 'network', 'captcha', 'transport'])
def test_error_row_is_scrolled_into_view_and_focused(browser, rendered, width, height, place, kind):
    move = '<script>document.querySelector(".bioco-form-fields").before(document.querySelector(".bioco-form-state-error"))</script>'
    hung = '<script>delete window.turnstile;BIOCO_FORMS_TURNSTILE_TIMEOUT_MS=100;document.head.appendChild=(node)=>node;</script>' if kind == 'transport' else ''
    page, context = open_page(browser, HEADER + hung + rendered['public'] + (move if place == 'above' else ''), width)
    try:
        page.set_viewport_size({'width': width, 'height': height})
        fill(page)
        text = {'rejected': 'Bitte prüfen', 'network': 'Es ist ein Fehler aufgetreten', 'captcha': 'kein Roboter', 'transport': 'konnte nicht geladen werden'}[kind]
        page.evaluate('window.answers.push({status:400,body:{success:false,error:"Bitte prüfen",fieldErrors:{depot:"Depot fehlt"}}})')
        if kind == 'network':
            page.evaluate('()=>{window.fetch=()=>Promise.reject(new Error());}')
        if kind == 'transport':
            page.wait_for_function('document.querySelector(".bioco-form-scope").dataset.biocoFormState==="error"')
        if kind == 'captcha':
            page.evaluate('window.captcha["expired-callback"]()')
        # The button sits at the lower edge, as after scrolling through the fields.
        page.evaluate('document.querySelector("[type=submit]").scrollIntoView({block:"end"})')
        page.evaluate('document.querySelector("[type=submit]").click()')
        page.wait_for_function('document.activeElement.classList.contains("bioco-form-state-error")')
        assert on_screen(page, text)
    finally:
        context.close()


@pytest.mark.parametrize('content', ['<div style="display:none">Text</div>', '<div style="opacity:0">Text</div>', '<div style="visibility:hidden">Text</div>', ' <style>p{}</style>', '<noscript>Text</noscript>', '<svg><title>Text</title></svg>', ''])
@pytest.mark.parametrize('answer,state,text', [('{status:502,body:{success:false,error:"Störung"}}', 'error', 'Störung'), (SUCCESS, 'success', 'Danke für deine Anfrage')])
def test_outcome_row_without_visible_text_leaves_the_message_to_the_status_area(browser, rendered, content, answer, state, text):
    page, context = open_page(browser, rendered['public'])
    try:
        page.evaluate('(html)=>document.querySelectorAll(".bioco-form-state-error,.bioco-form-state-success").forEach((row)=>{row.innerHTML=html;})', content)
        fill(page)
        page.evaluate('window.answers.push(' + answer + ')')
        send(page, 1, state)
        assert page.get_by_role('status').is_visible() and text in page.get_by_role('status').inner_text()
    finally:
        context.close()


# Limit: inside a group with visibility:hidden, a row with visibility:hidden of its own looks the same as its neighbours.
@pytest.mark.parametrize('closed,place', [(closed, place) for closed in ('display:none', 'visibility:hidden', 'opacity:0')
    for place in ('own row', 'state-success', 'state-error', 'display:none', 'visibility:hidden', 'opacity:0')
    if (closed, place) != ('visibility:hidden', 'visibility:hidden')])
@pytest.mark.parametrize('answer,state', [(CONFLICT, 'error'), (DUPLICATE, 'success')])
def test_opened_group_around_the_whole_form_shows_captcha_and_message(browser, rendered, closed, place, answer, state):
    group = '''<script>{const scope=document.querySelector('.bioco-form-scope'),group=document.createElement('div'),place='%s',
        box=document.querySelector('.bioco-native-controller'); group.id='group'; group.style.cssText='%s';
        if (place.startsWith('state')) document.querySelector('.bioco-form-'+place).prepend(box);
        else if (place.includes(':')) document.querySelector('.bioco-form-controller').style.cssText=place;
        group.append(...scope.childNodes); scope.append(group);
        document.querySelector('[data-form-captcha]').textContent='Sicherheitsprüfung';}</script>''' % (place, closed)
    page, context = open_page(browser, rendered['public'] + group)
    try:
        # It opens together with the fields, not before them.
        assert page.locator('#group .bioco-native-controller').count() == 1
        page.evaluate('document.getElementById("group").style.cssText=""')
        opaque = '(node)=>{for(;node;node=node.parentElement)if(getComputedStyle(node).opacity==="0")return false;return true;}'
        captcha = page.get_by_text('Sicherheitsprüfung')
        assert captcha.is_visible() and captcha.evaluate(opaque)
        fill(page)
        page.evaluate('window.answers.push(' + answer + ')')
        send(page, 1, state)
        status = page.get_by_role('status')
        assert status.is_visible() and status.evaluate(opaque) and 'bereits erhalten' in status.inner_text()
        assert status.evaluate('(node)=>node===document.activeElement')
    finally:
        context.close()


@pytest.mark.parametrize('place', ['row', 'column', 'group'])
@pytest.mark.parametrize('answer,text', [(SUCCESS, 'Danke für deine Anfrage'), (DUPLICATE, 'bereits erhalten')])
def test_success_row_inside_the_fields_still_confirms_the_request(browser, rendered, place, answer, text):
    move = '''<script>{const fields=document.querySelector('.bioco-form-fields'),row=document.querySelector('.bioco-form-state-success'),place='%s';
        if (place==='row') fields.append(row);
        if (place==='column') fields.firstElementChild.append(row);
        if (place==='group') {const scope=document.querySelector('.bioco-form-scope'),group=document.createElement('div');
            group.className='bioco-form-fields';group.append(...scope.childNodes);scope.append(group);}}</script>''' % place
    page, context = open_page(browser, HEADER + rendered['public'] + move)
    try:
        fill(page)
        page.evaluate('window.answers.push(' + answer + ')')
        send(page, 1, 'success')
        page.wait_for_function('document.activeElement.classList.contains("form-message")')
        assert on_screen(page, text) and page.get_by_text(text).filter(visible=True).count() == 1
    finally:
        context.close()


def test_error_from_loading_shows_once_after_the_group_opens(browser, rendered):
    group = '''<script>delete window.turnstile;BIOCO_FORMS_TURNSTILE_TIMEOUT_MS=100;document.head.appendChild=(node)=>node;
        {const scope=document.querySelector('.bioco-form-scope'),group=document.createElement('div');group.id='group';
        group.style.display='none';group.append(...scope.childNodes);scope.append(group);}</script>'''
    page, context = open_page(browser, rendered['public'] + group)
    try:
        page.wait_for_function('document.querySelector(".bioco-form-scope").dataset.biocoFormState==="error"')
        page.evaluate('document.getElementById("group").style.display=""')
        assert page.get_by_text('konnte nicht geladen werden').filter(visible=True).count() == 1
    finally:
        context.close()


def test_failed_captcha_script_on_load_neither_scrolls_nor_takes_focus(browser, rendered):
    page, context = open_page(browser, HEADER + '<script>delete window.turnstile;BIOCO_FORMS_TURNSTILE_TIMEOUT_MS=100;document.head.appendChild=(node)=>node;</script>' + rendered['public'])
    try:
        page.wait_for_function('document.querySelector(".bioco-form-scope").dataset.biocoFormState==="error"')
        assert page.evaluate('scrollY') == 0 and page.evaluate('document.activeElement===document.body')
    finally:
        context.close()


@pytest.mark.parametrize('style', ['display:none!important', 'visibility:hidden', 'opacity:0'])
@pytest.mark.parametrize('hidden', ['.bioco-form-controller', '.bioco-form-controller > .c'])
@pytest.mark.parametrize('answer,state,text', [(CONFLICT, 'error', 'bereits erhalten'), (DUPLICATE, 'success', 'bereits erhalten')])
def test_hidden_connection_row_hides_neither_captcha_nor_message(browser, rendered, style, hidden, answer, state, text):
    extra = '<style>%s{%s}</style><script>document.querySelector("[data-form-captcha]").textContent="Sicherheitsprüfung";</script>' % (hidden, style)
    page, context = open_page(browser, rendered['public'] + extra)
    try:
        opaque = '(node)=>{for(;node;node=node.parentElement)if(getComputedStyle(node).opacity==="0")return false;return true;}'
        captcha = page.get_by_text('Sicherheitsprüfung')
        assert captcha.is_visible() and captcha.evaluate(opaque)
        fill(page)
        page.evaluate('window.answers.push(' + answer + ')')
        send(page, 1, state)
        message = page.get_by_role('status')
        assert message.is_visible() and message.evaluate(opaque) and text in message.inner_text()
    finally:
        context.close()


def test_row_waiting_for_its_divi_animation_keeps_the_connection(browser, rendered):
    page, context = open_page(browser, rendered['public'].replace('bioco-form-controller', 'bioco-form-controller et_animated')
                              + '<style>.et_animated{opacity:0}</style>')
    try:
        assert page.locator('.bioco-form-controller .bioco-native-controller').count() == 1
    finally:
        context.close()


@pytest.mark.parametrize('outer,inner', [('fields', 'state-success'), ('fields', 'state-error'), ('state-error', 'state-success'), ('fields', 'fields')])
def test_captcha_and_message_survive_nested_rows(browser, rendered, outer, inner):
    nest = '''<script>{const outer=document.querySelector('.bioco-form-%s'),row=document.createElement('div'),box=document.querySelector('.bioco-native-controller');
        row.className='bioco-form-%s'; row.append(box); outer.prepend(row);
        document.querySelector('[data-form-captcha]').textContent='Sicherheitsprüfung';}</script>''' % (outer, inner)
    page, context = open_page(browser, rendered['public'] + nest)
    try:
        assert page.get_by_text('Sicherheitsprüfung').is_visible()
        fill(page)
        page.evaluate('window.answers.push(' + DUPLICATE + ')')
        send(page, 1, 'success')
        assert page.get_by_role('status').is_visible() and 'bereits erhalten' in page.get_by_role('status').inner_text()
    finally:
        context.close()


@pytest.mark.parametrize('style', ['display:none!important', 'visibility:hidden', 'opacity:0'])
def test_emptied_conflict_text_and_hidden_outcome_rows_still_show_a_message(browser, rendered, style):
    extra = '''<style>.bioco-form-state-error,.bioco-form-state-success{%s}</style><script>{const form=document.querySelector('form[data-native-controller]'),
        config=JSON.parse(form.dataset.biocoInstanceConfig);config.conflictError='';form.dataset.biocoInstanceConfig=JSON.stringify(config);}</script>''' % style
    page, context = open_page(browser, rendered['public'] + extra)
    try:
        fill(page)
        page.evaluate('window.answers.push(' + CONFLICT + ')')
        send(page, 1, 'error')
        assert page.get_by_role('status').inner_text() == 'Allgemein'
        page.wait_for_function('!document.querySelector("[type=submit]").disabled')
        send(page, 2, 'success')
        assert 'Danke für deine Anfrage' in page.get_by_role('status').inner_text()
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
