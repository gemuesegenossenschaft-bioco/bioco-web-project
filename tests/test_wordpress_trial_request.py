"""#234 non-binding trial subscription requests: REST, storage, mail, administration.

Keep/Replace/Remove map: tests/README.md. The real handler, depot catalog and
storage code run; WordPress storage, mail and CAPTCHA are local fakes.
"""
import html
import json
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SITEVERIFY = 'https://challenges.cloudflare.com/turnstile/v0/siteverify'

PHP = r'''
error_reporting(E_ALL);
set_error_handler(function($severity,$message) {throw new ErrorException($message,0,$severity);});
define('ABSPATH', __DIR__);
$scenario = json_decode($argv[1], true);
$options = ['bioco_form_messages'=>['shared'=>['captcha'=>'captcha','generic'=>'generic','missing_fields'=>'missing','required_field'=>'required','email'=>'email','privacy'=>'privacy']]];
$mails=[]; $network=[]; $record_at_mail=null; $routes=[]; $hooks=[]; $menus=[];
function add_action($name,$callback,...$args) {$GLOBALS['hooks'][$name][]=$callback;}
function register_rest_route($namespace,$route,$args) {$GLOBALS['routes'][$namespace.$route]=$args;}
function __($text,...$args) {return $text;}
// Like WordPress: an absent option is remembered until the cache entry is removed.
$cache=['options'=>['notoptions'=>[]]];
function wp_cache_get($key,$group) {return $GLOBALS['cache'][$group][$key] ?? false;}
function wp_cache_set($key,$value,$group) {$GLOBALS['cache'][$group][$key]=$value; return true;}
function wp_cache_delete($key,$group) {unset($GLOBALS['cache'][$group][$key]); return true;}
function get_option($key,$default=false) {
    if (isset($GLOBALS['cache']['options']['notoptions'][$key])) return $default;
    if (!array_key_exists($key,$GLOBALS['options'])) {$GLOBALS['cache']['options']['notoptions'][$key]=true; return $default;}
    return $GLOBALS['options'][$key];
}
// Another request stores the same submission between this request's lookup and its insert.
function compete($key,$record) {
    if (!isset($GLOBALS['scenario']['race']) || array_key_exists($key,$GLOBALS['options'])) return;
    foreach ($GLOBALS['scenario']['race'] as $field=>$value) $record['data'][$field]=$value;
    $record['fingerprint']=hash('sha256',json_encode($record['data'])); $record['created_at']='competitor';
    $GLOBALS['options'][$key]=$record;
}
function maybe_serialize($v) {return serialize($v);}
function add_option($key,$value,$deprecated='',$autoload=true) {
    if ($GLOBALS['scenario']['storage_failure'] ?? false) return false;
    if (array_key_exists($key,$GLOBALS['options'])) return false;
    compete($key,$value); // WordPress overwrites a concurrent row and still reports success.
    unset($GLOBALS['cache']['options']['notoptions'][$key]);
    $GLOBALS['options'][$key]=$value; return true;
}
// Like wpdb: a failed query lands in the PHP error log with all its data, unless errors are suppressed.
function update_option($key,$value,$autoload=null) {
    if ($GLOBALS['scenario']['update_failure'] ?? false) {
        if (!$GLOBALS['wpdb']->suppressed) fwrite(STDERR,'WordPress database error for query '.serialize($value));
        return false;
    }
    $GLOBALS['options'][$key]=$value; return true;
}
function get_posts($args) {
    $found=array_filter($GLOBALS['scenario']['depots'],fn($d)=>in_array($d['status'] ?? 'publish',(array)$args['post_status'],true)
        // Like MySQL: the collation treats blank and invisible characters as equal to an empty password.
        && (!isset($args['has_password']) || $args['has_password']===(preg_replace('/[\s\p{Z}\p{C}]+/u','',$d['password'] ?? '')!=='')));
    return array_map(fn($d,$i)=>(object)['ID'=>$i,'post_title'=>$d['name'],'post_password'=>$d['password'] ?? ''],$found,array_keys($found));
}
function metadata_exists($type,$id,$key) {return $key==='depot_public' && isset($GLOBALS['scenario']['depots'][$id]['public']);}
function get_post_meta($id,$key,$single) {return $key==='depot_public' ? $GLOBALS['scenario']['depots'][$id]['public'] : '';}
function home_url($path='') {return 'https://bioco.ch'.$path;}
function wp_get_environment_type() {return 'production';}
function wp_date($format) {return $GLOBALS['today'] ?? '2026-12-30';}
function wp_json_encode(...$args) {return json_encode(...$args);}
function sanitize_text_field($value) {return trim(preg_replace('/\s+/',' ',strip_tags($value)));}
function sanitize_textarea_field($value) {return trim(strip_tags($value));}
// Like WordPress: silently drops characters that an address may not contain.
function sanitize_email($value) {return preg_replace('/[^a-zA-Z0-9.@_+-]/','',$value);}
function is_email($value) {return filter_var($value,FILTER_VALIDATE_EMAIL);}
function wp_salt($scheme) {return $GLOBALS['scenario']['salt'] ?? 'test-salt';}
function wp_unslash($value) {return $value;}
function wp_remote_post($url,$args) {$GLOBALS['network'][]=[$url,$args['body']['response']]; return ['code'=>200,'body'=>json_encode(['success'=>$args['body']['response']==='valid-token'])];}
function wp_remote_retrieve_response_code($r) {return $r['code'];}
function wp_remote_retrieve_body($r) {return $r['body'];}
function is_wp_error($v) {return false;}
function records() {return array_filter($GLOBALS['options'],fn($key)=>str_starts_with($key,'bioco_trial_request_'),ARRAY_FILTER_USE_KEY);}
function wp_mail($to,$subject,$body,$headers) {
    $GLOBALS['mails'][]=compact('to','subject','body','headers');
    $GLOBALS['record_at_mail']=array_values(records())[0] ?? null;
    if ($GLOBALS['scenario']['mail']==='throw') throw new Exception('transport down');
    return $GLOBALS['scenario']['mail']==='sent';
}
class WP_REST_Request {function __construct(public $data){} function get_json_params(){return $this->data;}}
class WP_REST_Response {function __construct(public $data,public $status){}}
function add_management_page(...$args) {$GLOBALS['menus'][]=$args;}
function current_user_can($cap) {if($cap!=='manage_options')throw new Exception('wrong capability');return $GLOBALS['scenario']['admin'] ?? true;}
function wp_die(...$args) {echo 'DENIED';}
// Like WordPress: existing entities are not encoded a second time.
function esc_html($s) {return htmlspecialchars($s,ENT_QUOTES,'UTF-8',false);}
function esc_url($s) {return htmlspecialchars($s,ENT_QUOTES);}
function admin_url($s) {return '/wp-admin/'.$s;}
function maybe_unserialize($s) {return unserialize($s);}
class DB {
    public $options='prefix_options'; public $queries=0; public $last_error=''; public $reconnect_retries=5; public $locks=[]; public $lock_names=[];
    function esc_like($text) {return addcslashes($text,'_%\\');}
    function query($q) {if (!str_contains($q['sql'],'RELEASE_LOCK')) throw new Exception('unexpected query'); unset($this->locks[$q['args'][0]]); return 1;}
    // One holder per name. A rival request finishes completely while this one waits for the lock.
    function get_var($q) {
        if (str_contains($q['sql'],'GET_LOCK')) {
            if (strlen($q['args'][0])>64) throw new Exception('MySQL refuses longer names');
            if ($rival=$GLOBALS['scenario']['rival'] ?? null) {unset($GLOBALS['scenario']['rival']); $GLOBALS['rival']=$GLOBALS['route']['callback'](new WP_REST_Request($rival))->data;}
            if (array_key_exists('lock',$GLOBALS['scenario'])) return $GLOBALS['scenario']['lock'];
            if (isset($this->locks[$q['args'][0]])) throw new Exception('lock is taken');
            $this->locks[$q['args'][0]]=true; $this->lock_names[]=$q['args'][0]; return '1';
        }
        if (!$this->locks || $this->reconnect_retries!==0) throw new Exception('The comparison needs the lock');
        if ($GLOBALS['scenario']['lookup_failure'] ?? false) {$this->last_error='lost connection'; return null;}
        [$prefix,$content]=array_map(fn($like)=>trim(stripslashes($like),'%'),$q['args']);
        foreach (array_reverse($GLOBALS['options'],true) as $key=>$value) if (str_starts_with($key,$prefix) && str_contains(serialize($value),$content)) return serialize($value);
        return null;
    }
    function suppress_errors($on) {$was=$this->suppressed; $this->suppressed=$on; return $was;}
    public $suppressed=false;
    // The unique option name decides, whatever a cached lookup said before.
    function insert($table,$row) {
        if ($table!==$this->options || !in_array($row['autoload'],['off','no'],true)) throw new Exception('Personal data must not autoload');
        if (!$this->suppressed) throw new Exception('A duplicate would log personal data');
        if ($GLOBALS['scenario']['storage_failure'] ?? false) return false;
        compete($row['option_name'],unserialize($row['option_value']));
        if (array_key_exists($row['option_name'],$GLOBALS['options'])) return false;
        $GLOBALS['options'][$row['option_name']]=unserialize($row['option_value']);
        return 1;
    }
    function prepare($sql,...$args) {return ['sql'=>$sql,'args'=>$args];}
    function get_results($q) {
        $this->queries++;
        [$pattern,$like,$offset]=$q['args']; $rows=[];
        $part=trim(stripslashes($like),'%');
        foreach ($GLOBALS['options'] as $key=>$value) if (preg_match('/'.$pattern.'/',$key) && str_contains(serialize($value),$part)) $rows[]=(object)['option_value'=>serialize($value)];
        return array_slice(array_reverse($rows),$offset,50);
    }
}
$wpdb=new DB;
putenv('TURNSTILE_SECRET_KEY=mock'); putenv('NEXT_PUBLIC_TURNSTILE_SITE_KEY=mock'); putenv('BIOCO_FORMS_RECIPIENT');
require 'wordpress/web/app/mu-plugins/bioco-content/catalog.php';
require 'wordpress/web/app/mu-plugins/bioco-forms/bioco-forms.php';
foreach ($hooks['rest_api_init'] as $callback) $callback();
$route=$routes['bioco/v1/trial-request'];
$responses=[];
foreach ($scenario['items'] as $index=>$item) {if ($index && isset($scenario['later'])) {$today=$scenario['later']['today'] ?? null; if (isset($scenario['later']['rival'])) $scenario['rival']=$scenario['later']['rival']; $scenario['depots']=$scenario['later']['depots'] ?? $scenario['depots'];
    foreach (array_keys(records()) as $key) $options[$key]['created_at']=gmdate('c',strtotime($options[$key]['created_at'])-(int)($scenario['later']['seconds'] ?? 0));} $r=$route['callback'](new WP_REST_Request($item)); $responses[]=['status'=>$r->status,'data'=>$r->data];}
foreach ($scenario['foreign'] ?? [] as $key=>$value) $options[$key]=$value;
foreach ($hooks['admin_menu'] as $callback) if ((new ReflectionFunction($callback))->getFileName()===realpath('wordpress/web/app/mu-plugins/bioco-forms/trial-request.php')
    || (new ReflectionFunction($callback))->getFileName()===realpath('wordpress/web/app/mu-plugins/bioco-forms/membership.php')) $callback();
$pages=[];
foreach ($menus as $menu) {ob_start(); $menu[4](); $pages[$menu[3]]=['title'=>$menu[1],'cap'=>$menu[2],'html'=>ob_get_clean()];}
echo json_encode(['method'=>$route['methods'],'responses'=>$responses,'mails'=>$mails,'network'=>$network,'record_at_mail'=>$record_at_mail,'records'=>records(),'pages'=>$pages,'queries'=>$wpdb->queries,'suppressed'=>$wpdb->suppressed,'rival'=>$rival ?? null,'locks'=>$wpdb->locks,'lock_names'=>$wpdb->lock_names,'retries'=>$wpdb->reconnect_retries]);
'''

DEPOTS = [{'name': 'Baden'}, {'name': 'Müller &amp; Co'}, {'name': 'Intern', 'public': ''},
          {'name': 'Entwurf', 'status': 'draft'}, {'name': 'Geschützt', 'public': '1', 'password': 'geheim'},
          {'name': 'Geschützt Null', 'public': '1', 'password': '0'},
          *[{'name': f'Geschützt {code}', 'public': '1', 'password': chr(code)} for code in (0x20, 0xA0, 0x200B)]]


def valid(**changes):
    return {'submissionId': 'a' * 32, 'name': 'Test Person', 'email': 'test@example.test', 'phone': '056 123 45 67',
            'depot': 'Baden', 'start_date': '2027-03-01', 'notes': 'Ab März\noder später', 'privacy_accept': True,
            'captchaToken': 'valid-token', **changes}


def submit(*items, mail='sent', **scenario):
    payload = {'items': items or [valid()], 'mail': mail, 'depots': DEPOTS, **scenario}
    result = subprocess.run(['php', '-r', PHP, json.dumps(payload)], cwd=ROOT, text=True, capture_output=True)
    assert result.returncode == 0 and not result.stderr, result.stdout + result.stderr
    return json.loads(result.stdout)


def test_request_is_stored_completely_before_the_team_is_notified():
    result = submit()
    assert result['method'] == 'POST'
    answer = result['responses'][0]
    assert answer['status'] == 200 and answer['data']['success'] is True and answer['data']['receipt']
    record, = result['records'].values()
    assert record['data'] == {k: v for k, v in valid().items() if k != 'captchaToken'}
    assert record['notification'] == 'sent' and record['receipt'] == answer['data']['receipt']
    assert result['record_at_mail']['data'] == record['data']
    assert result['record_at_mail']['notification'] == 'pending'
    mail, = result['mails']
    assert mail['to'] == 'info@bioco.ch'
    assert mail['subject'] == 'Probeabo-Anfrage (unverbindlich): Test Person'
    assert 'Reply-To: test@example.test' in mail['headers']
    for text in ('keine Buchung', 'Test Person', '056 123 45 67', 'Gewünschtes Depot: Baden',
                 'Gewünschter Start: 01.03.2027', 'Ab März\noder später', record['receipt']):
        assert text in mail['body']


@pytest.mark.parametrize('mail', ['false', 'throw'])
def test_mail_failure_keeps_the_request_and_marks_it_for_followup(mail):
    result = submit(mail=mail)
    assert result['responses'][0]['status'] == 200
    record, = result['records'].values()
    assert record['notification'] == 'failed' and record['data']['name'] == 'Test Person'
    assert 'Mail: fehlgeschlagen' in result['pages']['bioco-trial-requests']['html']


def test_failed_status_update_keeps_personal_data_out_of_the_error_log():
    # submit() refuses any output on stderr, where the PHP error log goes.
    result = submit(update_failure=True)
    assert result['responses'][0]['status'] == 200 and result['suppressed'] is False
    record, = result['records'].values()
    assert record['notification'] == 'pending' and record['data']['name'] == 'Test Person'
    assert 'Mail: offen' in result['pages']['bioco-trial-requests']['html']


def test_retry_returns_the_same_receipt_without_second_record_or_mail():
    result = submit(valid(), valid())
    assert result['responses'][0] == result['responses'][1]
    assert len(result['records']) == len(result['mails']) == 1


@pytest.mark.parametrize('later', [{'depots': [{'name': 'Umbenannt'}]}, {'depots': []}, {'today': '2027-03-02'}])
def test_retry_succeeds_after_the_depot_list_or_the_day_changed(later):
    result = submit(valid(), valid(), later=later)
    assert result['responses'][0] == result['responses'][1] and result['responses'][1]['status'] == 200
    assert len(result['records']) == len(result['mails']) == 1
    # The stored request decides first: a changed retry is a conflict, not a depot or date error.
    for other in ({'notes': 'Geändert'}, {'depot': 'Anderes'}, {'privacy_accept': False}, {'email': 'falsch'}):
        changed = submit(valid(), valid(**other), later=later)
        assert [r['status'] for r in changed['responses']] == [200, 400] and len(changed['records']) == len(changed['mails']) == 1
        assert changed['responses'][1]['data']['conflict'] is True
        assert list(changed['responses'][1]['data']['fieldErrors']) == ['submissionId']
    new = submit(valid(), valid(submissionId='c' * 32, notes='Neu'), later=later)
    assert new['responses'][1]['status'] == 400 and 'conflict' not in new['responses'][1]['data']


def test_changed_data_cannot_reuse_a_submission_and_storage_failure_is_reported():
    changed = submit(valid(), valid(depot='Müller & Co'))
    assert [r['status'] for r in changed['responses']] == [200, 400]
    assert changed['responses'][1]['data']['conflict'] is True
    assert next(iter(changed['records'].values()))['data']['depot'] == 'Baden'
    failed = submit(storage_failure=True)
    assert failed['responses'][0]['status'] == 502
    assert failed['responses'][0]['data']['success'] is False
    assert failed['mails'] == [] and failed['records'] == []


@pytest.mark.parametrize('field,value', [
    *[(field, value) for field in ('name', 'email', 'phone', 'depot', 'start_date') for value in (None, '', '  ', [], ['Baden'], 5, True)],
    ('name', '<b></b>'), ('email', 'keine-adresse'), ('email', 'gabi müller@example.test'), ('email', 'gabi(x)@example.test'), ('email', 'gabi@exam ple.test'),
    ('depot', 'Erfundenes Depot'), ('depot', 'Intern'), ('depot', 'Entwurf'), ('depot', 'Geschützt'), ('depot', 'Geschützt Null'), *[('depot', f'Geschützt {code}') for code in (0x20, 0xA0, 0x200B)], ('depot', 'baden'), ('depot', 'Baden\n'),
    ('start_date', '2027-02-30'), ('start_date', '2027-03'), ('start_date', '01.03.2027'), ('start_date', '2026-12-29'),
    ('start_date', '2027-03-01\n'), ('start_date', '0000-00-00'),
    ('start_date', '\0'), ('start_date', '\x002027-03-01'), ('start_date', '2027-\x0003-01'), ('start_date', '2027-03-01\0'),
    *[('notes', value) for value in (None, ['x'], [], {'a': 1}, 5, 0, True, False)],
    ('privacy_accept', False), ('privacy_accept', None), ('privacy_accept', 'false'), ('privacy_accept', 1),
    ('submissionId', None), ('submissionId', ''), ('submissionId', 'zu-kurz'), ('submissionId', ['a' * 32]), ('submissionId', 'a' * 32 + '\n'),
])
def test_invalid_input_names_the_field_and_has_no_effect(field, value):
    result = submit(valid(**{field: value}))
    answer = result['responses'][0]
    assert answer['status'] == 400 and answer['data']['success'] is False and 'conflict' not in answer['data']
    assert list(answer['data']['fieldErrors']) == [field] and answer['data']['fieldErrors'][field]
    assert result['records'] == [] and result['mails'] == []


@pytest.mark.parametrize('field', ['name', 'email', 'phone', 'depot', 'start_date', 'privacy_accept', 'submissionId'])
def test_missing_required_field_is_rejected(field):
    data = valid()
    del data[field]
    result = submit(data)
    assert result['responses'][0]['status'] == 400 and field in result['responses'][0]['data']['fieldErrors']
    assert result['records'] == []


@pytest.mark.parametrize('notes', [None, ['x'], [], {'a': 1}, 5, 0, True, False])
def test_unreadable_notes_never_count_as_a_retry_without_notes(notes):
    result = submit(valid(notes=''), valid(notes=notes))
    assert [r['status'] for r in result['responses']] == [200, 400]
    assert result['responses'][1]['data']['conflict'] is True
    assert len(result['records']) == len(result['mails']) == 1


def test_notes_are_optional_and_today_is_a_valid_start():
    data = valid(start_date='2026-12-30')
    del data['notes']
    # A missing field and an empty text say the same.
    result = submit(data, dict(data, notes=''))
    assert [r['status'] for r in result['responses']] == [200, 200] and len(result['records']) == 1


@pytest.mark.parametrize('token', ['invalid', '', None, ['valid-token']])
def test_captcha_is_checked_before_anything_else(token):
    result = submit(valid(captchaToken=token, name=''))
    assert result['responses'][0] == {'status': 400, 'data': {'success': False, 'error': 'captcha'}}
    assert result['records'] == [] and result['mails'] == []
    assert all(url == SITEVERIFY for url, _ in result['network'])


def test_depot_names_match_what_the_browser_submits():
    result = submit(valid(depot='Müller & Co'))
    assert result['responses'][0]['status'] == 200
    assert 'Gewünschtes Depot: Müller & Co' in result['mails'][0]['body']


@pytest.mark.parametrize('title,name', [('A &amp; B', 'A & B'), ('A &amp;amp; B', 'A &amp; B'), ('&amp;#65;', '&#65;'),
    ('Baden\r\nNord', 'Baden Nord'), ('  Baden \t Süd ', 'Baden Süd'), ('Baden\u00a0West', 'Baden West')])
def test_depot_title_becomes_one_line_of_plain_text(title, name):
    result = submit(valid(depot=name), depots=[{'name': title}])
    assert result['responses'][0]['status'] == 200
    assert next(iter(result['records'].values()))['data']['depot'] == name


def test_without_depot_records_no_request_can_be_accepted():
    result = submit(depots=[])
    assert list(result['responses'][0]['data']['fieldErrors']) == ['depot']


def test_simultaneous_identical_request_neither_mails_nor_overwrites():
    result = submit(race={})
    answer = result['responses'][0]
    assert answer['status'] == 200
    record, = result['records'].values()
    assert record['created_at'] == 'competitor' and record['receipt'] == answer['data']['receipt']
    assert result['mails'] == []


def test_simultaneous_different_request_is_a_conflict_and_keeps_the_first():
    result = submit(race={'notes': 'Zuerst gespeichert'})
    assert result['responses'][0]['status'] == 400 and result['responses'][0]['data']['conflict'] is True
    record, = result['records'].values()
    assert record['data']['notes'] == 'Zuerst gespeichert' and record['created_at'] == 'competitor'
    assert result['mails'] == []


def requests(result):
    return [record for record in result['records'].values() if 'data' in record]


SAME = {'email': 'TEST@Example.test', 'name': '  Test   Person ', 'phone': '056/123-45.67', 'notes': 'Ab März oder später '}


@pytest.mark.parametrize('changes', [{}, SAME])
def test_same_request_from_another_page_view_answers_with_the_first_reference(changes):
    result = submit(valid(), valid(submissionId='b' * 32, **changes), valid(submissionId='c' * 32, **changes))
    first, *others = [r['data'] for r in result['responses']]
    assert [r['status'] for r in result['responses']] == [200] * 3
    assert 'duplicate' not in first and others == [dict(first, duplicate=True)] * 2
    record, = requests(result)
    assert len(result['mails']) == 1
    assert record['data']['submissionId'] == 'a' * 32 and record['data']['email'] == 'test@example.test'
    assert result['locks'] == [] and result['retries'] == 5


@pytest.mark.parametrize('changes', [
    {'email': 'andere@example.test'}, {'name': 'Andere Person'}, {'phone': '056 123 45 68'}, {'depot': 'Müller & Co'},
    {'start_date': '2027-03-02'}, {'notes': 'Ab April'}, {'notes': ''},
])
def test_any_other_detail_makes_a_new_request(changes):
    result = submit(valid(), valid(submissionId='b' * 32, **changes))
    assert [r['status'] for r in result['responses']] == [200, 200]
    assert 'duplicate' not in result['responses'][1]['data']
    assert len(result['records']) == len(result['mails']) == 2


@pytest.mark.parametrize('changes', [
    {'email': 'andere@example.test'}, {'name': 'Andere Person'}, {'phone': '056 123 45 68'}, {'depot': 'Müller & Co'},
    {'start_date': '2027-03-02'}, {'notes': 'Ab April'},
])
def test_an_identity_answered_as_duplicate_stays_bound_to_that_request(changes):
    # The second page view never saw its answer and sends again, unchanged or edited.
    second = valid(submissionId='b' * 32)
    result = submit(valid(), second, second, dict(second, **changes))
    first, duplicate, repeated, changed = result['responses']
    assert duplicate == repeated and duplicate['data'] == dict(first['data'], duplicate=True)
    assert changed['status'] == 400 and changed['data']['conflict'] is True
    assert len(requests(result)) == len(result['mails']) == 1
    # The binding holds no personal data and does not show up for the team.
    binding, = [record for record in result['records'].values() if 'data' not in record]
    assert 'Test Person' not in json.dumps(binding) and 'example.test' not in json.dumps(binding)
    assert result['pages']['bioco-trial-requests']['html'].count('<details>') == 1
    late = submit(valid(), second, second, later={'seconds': 50000})
    assert [r['status'] for r in late['responses']] == [200] * 3 and len(requests(late)) == 1


def test_an_identity_used_twice_at_the_same_time_is_bound_only_once():
    second = valid(submissionId='b' * 32)
    # The edited retry is stored while the duplicate with the same identity waits for its lock.
    result = submit(valid(), second, later={'rival': dict(second, notes='Geändert')})
    assert result['responses'][1]['status'] == 400 and result['responses'][1]['data']['conflict'] is True
    assert len(requests(result)) == len(result['mails']) == 2 and len(result['records']) == 2


@pytest.mark.parametrize('later', [
    {'today': '2027-03-02'}, {'depots': []}, {'depots': [{'name': 'Umbenannt'}]}, {'depots': [{'name': 'Baden', 'status': 'draft'}]},
    {'depots': [{'name': 'Baden', 'public': ''}]}, {'depots': [{'name': 'Baden', 'password': 'geheim'}], 'today': '2027-03-02'},
])
def test_same_request_is_recognized_after_midnight_or_a_depot_change(later):
    result = submit(valid(), valid(submissionId='b' * 32), later=later)
    assert result['responses'][1] == {'status': 200, 'data': dict(result['responses'][0]['data'], duplicate=True)}
    assert len(requests(result)) == len(result['mails']) == 1
    # Anything else still has to meet the current rules.
    for changes in ({'notes': 'Anders'}, {'name': ''}, {'privacy_accept': False}):
        other = submit(valid(), valid(submissionId='b' * 32, **changes), later=later)
        assert other['responses'][1]['status'] == 400 and other['responses'][1]['data']['fieldErrors']
        assert len(other['records']) == len(other['mails']) == 1
    old = submit(valid(), valid(submissionId='b' * 32), later=dict(later, seconds=86401))
    assert old['responses'][1]['status'] == 400 and len(old['records']) == 1


@pytest.mark.parametrize('seconds,records', [(86400 - 60, 1), (86400 + 1, 2)])
def test_same_request_counts_as_new_after_one_day(seconds, records):
    result = submit(valid(), valid(submissionId='b' * 32), later={'seconds': seconds})
    assert [r['status'] for r in result['responses']] == [200, 200]
    assert len(requests(result)) == len(result['mails']) == records
    # The identity of one page view stays valid without a time limit.
    assert len(submit(valid(), valid(), later={'seconds': seconds})['records']) == 1


def test_simultaneous_same_requests_from_two_page_views_store_and_mail_once():
    # The other page view stores and mails while this request waits for the lock.
    result = submit(valid(), rival=valid(submissionId='b' * 32, **SAME))
    assert result['responses'][0]['data'] == dict(result['rival'], duplicate=True)
    assert len(requests(result)) == len(result['mails']) == 1
    other = submit(valid(), rival=valid(submissionId='b' * 32, notes='Andere Angaben'))
    assert len(other['records']) == len(other['mails']) == 2


@pytest.mark.parametrize('fault', [{'lock': '0'}, {'lock': None}, {'lookup_failure': True}])
def test_without_a_reliable_comparison_nothing_is_stored(fault):
    result = submit(**fault)
    assert result['responses'][0]['status'] == 502 and result['responses'][0]['data']['success'] is False
    assert result['records'] == [] and result['mails'] == [] and result['locks'] == []


def test_the_comparison_value_reveals_nothing_and_depends_on_the_installation():
    result, other = submit(), submit(salt='andere-installation')
    (record,), (foreign,) = result['records'].values(), other['records'].values()
    assert len(record['content']) == 64 and record['content'] != foreign['content']
    # Only this keyed value reaches the lock name and the query, which MySQL may log.
    assert result['lock_names'] == ['bioco_' + record['content'][:48]]
    assert record['content'] not in json.dumps([result['responses'], result['mails'], result['pages']])


def test_admin_lists_requests_apart_from_memberships():
    membership = {'status': 'accepted', 'adapter': 'local', 'receipt': 'local-membership', 'notification': 'sent',
                  'created_at': '2026-12-30', 'data': {'comment': 'Ordentliches Abo'}}
    result = submit(valid(notes='<script>alert(1)</script>Notiz & mehr'), foreign={'bioco_membership_' + 'b' * 64: membership})
    trial, normal = result['pages']['bioco-trial-requests'], result['pages']['bioco-memberships']
    assert trial['title'] == 'Probeabo-Anfragen' and trial['cap'] == 'manage_options'
    assert 'Probeabo-Anfrage' in trial['html'] and 'Mail: gesendet' in trial['html']
    assert 'Test Person' in trial['html'] and 'Notiz &amp; mehr' in trial['html'] and '<script>' not in trial['html']
    assert 'accepted' not in trial['html']
    assert 'Ordentliches Abo' not in trial['html'] and 'local-membership' not in trial['html']
    assert 'Ordentliches Abo' in normal['html'] and 'Probeabo' not in normal['html'] and 'Test Person' not in normal['html']


@pytest.mark.parametrize('name', ['A & B', 'A &amp; B', '&#65;', '&lt;b&gt;', '<b>'])
def test_admin_shows_the_exact_depot_name_and_readable_notes(name):
    title = name.replace('&', '&amp;')
    result = submit(valid(depot=name, notes='Ankunft &lt; 9 Uhr'), depots=[{'name': title}], mail='false')
    page = html.unescape(result['pages']['bioco-trial-requests']['html'])
    assert f'| {name} | Mail: fehlgeschlagen' in page and f'Gewünschtes Depot: {name}\n' in page
    assert 'Ankunft < 9 Uhr' in page


def test_admin_page_is_closed_to_other_roles():
    result = submit(admin=False)
    assert result['pages']['bioco-trial-requests']['html'] == 'DENIED' and result['queries'] == 0
