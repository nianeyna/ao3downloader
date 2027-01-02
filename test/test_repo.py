"""Tests for ao3downloader.repo — cloudflare detection, retry logic, login, marking."""

import json
import os
import xml.etree.ElementTree as ET
from unittest.mock import MagicMock

import pytest
import requests
from bs4 import BeautifulSoup

from ao3downloader import exceptions, strings
from ao3downloader.repo import Repository

from test.conftest import ebook_fixtures


AO3_URL = 'https://archiveofourown.org/works/123'
NON_AO3_URL = 'https://example.com/whatever'

# work id of the markedForLater fixture, used to derive the mark-as-read URL
MARKED_FOR_LATER_WORK_ID = '66326125'
MARKED_FOR_LATER_URL = strings.AO3_BASE_URL + '/works/' + MARKED_FOR_LATER_WORK_ID

FIXTURES_DIR = os.path.join(os.path.dirname(__file__), 'fixtures')


def _load_fixture(name: str) -> str:
    with open(os.path.join(FIXTURES_DIR, name + '.html'), encoding='utf-8') as f:
        return f.read()


# region is_cloudflare_response

def make_response(server='', content_type='text/html',
                  url='https://archiveofourown.org/works/123',
                  text='', status_code=200, headers=None):
    response = MagicMock()
    hdrs = {'Server': server, 'Content-Type': content_type}
    if headers:
        hdrs.update(headers)
    response.headers = hdrs
    response.url = url
    response.text = text
    response.status_code = status_code
    response.content = text.encode('utf-8') if isinstance(text, str) else text
    return response


def test_cloudflare_challenge_page():
    response = make_response(
        server='cloudflare',
        text='<html><head><title>Just a moment...</title></head></html>')
    assert Repository.is_cloudflare_response(response) is True


def test_cloudflare_attention_required():
    response = make_response(
        server='cloudflare',
        text='<html><head><title>Attention Required!</title></head></html>')
    assert Repository.is_cloudflare_response(response) is True


def test_cloudflare_access_denied():
    response = make_response(
        server='cloudflare',
        text='<html><head><title>Access denied</title></head></html>')
    assert Repository.is_cloudflare_response(response) is True


def test_cloudflare_wrapper_div():
    response = make_response(
        server='cloudflare',
        text='<html><body><div id="cf-wrapper">challenge</div></body></html>')
    assert Repository.is_cloudflare_response(response) is True


def test_normal_ao3_page():
    response = make_response(
        server='Apache',
        text='<html><head><title>A Work - Chapter 1</title></head></html>')
    assert Repository.is_cloudflare_response(response) is False


def test_ao3_behind_cloudflare_but_normal_page():
    response = make_response(
        server='cloudflare',
        text='<html><head><title>A Work - Chapter 1</title></head><body><div id="main"></div></body></html>')
    assert Repository.is_cloudflare_response(response) is False


def test_normal_download():
    response = make_response(
        server='cloudflare',
        content_type='application/epub+zip',
        url='https://archiveofourown.org/downloads/123/work.epub',
        text='')
    assert Repository.is_cloudflare_response(response) is False


def test_detected_without_server_header():
    response = make_response(
        server='',
        text='<html><head><title>Just a moment...</title></head></html>')
    assert Repository.is_cloudflare_response(response) is True


def test_cloudflare_challenge_script():
    response = make_response(
        server='cloudflare',
        text='<html><head><title>Unknown Title</title></head>'
             '<body><script>window._cf_chl_opt = {cvId: "3"};</script></body></html>')
    assert Repository.is_cloudflare_response(response) is True


def test_cloudflare_challenge_error_text_marker():
    response = make_response(
        server='',
        text='<html><body><span id="challenge-error-text">'
             'Enable JavaScript and cookies to continue</span></body></html>')
    assert Repository.is_cloudflare_response(response) is True


def test_cloudflare_marker_found_beyond_2048_bytes():
    # ao3's interstitial buries its markers ~5 KB in, after a large inline svg logo and <style>
    # block, so detection must scan the whole body. this guards against reintroducing a
    # response.text[:N] truncation.
    padding = '<!-- ' + 'x' * 5000 + ' -->'
    response = make_response(
        server='',
        text='<html><head>' + padding + '<script>window._cf_chl_opt = {};</script></head></html>')
    assert Repository.is_cloudflare_response(response) is True


def test_binary_content_type_not_scanned():
    # a real work file (epub/pdf/mobi/azw3) is never served as text/html; its bytes must not be
    # scanned as text, even if a marker string happens to appear in them.
    response = make_response(
        server='cloudflare',
        content_type='application/epub+zip',
        text='PK\x03\x04 ... _cf_chl_opt ... binary noise')
    assert Repository.is_cloudflare_response(response) is False


_HTML_DOWNLOAD_FIXTURES = (
    ebook_fixtures('23009290', '.html')
    + ebook_fixtures('218676', '.html')
    + ebook_fixtures('334557', '.html'))


@pytest.mark.parametrize('path', _HTML_DOWNLOAD_FIXTURES,
                         ids=[os.path.relpath(p, FIXTURES_DIR) for p in _HTML_DOWNLOAD_FIXTURES])
def test_real_html_download_not_flagged(path):
    # real AO3 HTML work downloads are text/html; now that detection no longer gates on the Server
    # header, make sure a genuine download is never mistaken for a challenge page.
    with open(path, encoding='utf-8') as f:
        html = f.read()
    response = make_response(server='', text=html)
    assert Repository.is_cloudflare_response(response) is False

# endregion


# region my_request — retry statuses

@pytest.mark.parametrize('status', sorted(Repository.retry_statuses))
def test_my_request_retries_on_retry_status_then_succeeds(mock_repo, status):
    failing = make_response(status_code=status)
    succeeding = make_response(status_code=200, text='ok')
    mock_repo.session.request.side_effect = [failing, succeeding]

    result = mock_repo.my_request('GET', AO3_URL)

    assert result is succeeding
    assert mock_repo.session.request.call_count == 2


def test_my_request_exhausts_max_retries_and_raises_invalid_status(mock_repo):
    mock_repo.max_retries = 2
    mock_repo.session.request.return_value = make_response(status_code=502)

    with pytest.raises(exceptions.InvalidStatusCodeException):
        mock_repo.my_request('GET', AO3_URL)

    # attempts 0, 1, 2 → 3 calls before raising
    assert mock_repo.session.request.call_count == 3


@pytest.fixture
def clock(monkeypatch) -> list[float]:
    """Makes time pass only while the repository sleeps. Holds the current time in its one element."""
    now = [0.0]

    def sleep(seconds: float) -> None:
        now[0] += seconds

    monkeypatch.setattr('ao3downloader.repo.sleep', sleep)
    monkeypatch.setattr('ao3downloader.repo.monotonic', lambda: now[0])
    return now


def test_my_request_max_seconds_stops_retrying_when_time_runs_out(mock_repo, clock):
    mock_repo.max_retries = 0  # unlimited, so only the time limit can end this
    mock_repo.retry_initial_delay = 1  # so the delays are 1, 2, 4, 8...
    mock_repo.session.request.return_value = make_response(status_code=502)

    with pytest.raises(exceptions.InvalidStatusCodeException):
        mock_repo.my_request('GET', AO3_URL, max_seconds=10)

    # retries after 1, 2 and 4 seconds end at 7 seconds. the next one would end at 15
    assert mock_repo.session.request.call_count == 4
    assert clock[0] == 7


def test_my_request_max_seconds_counts_the_time_each_attempt_takes(mock_repo, clock):
    mock_repo.max_retries = 0

    def slow_failure(*args, **kwargs):
        clock[0] += 40
        return make_response(status_code=502)

    mock_repo.session.request.side_effect = slow_failure

    with pytest.raises(exceptions.InvalidStatusCodeException):
        mock_repo.my_request('GET', AO3_URL, max_seconds=100)

    # the third attempt finishes after the limit (at about 120 seconds), so there is no fourth
    assert mock_repo.session.request.call_count == 3


def test_my_request_max_seconds_stops_waiting_out_429s(mock_repo, clock):
    mock_repo.session.request.return_value = make_response(status_code=429)

    with pytest.raises(exceptions.OutOfTimeException):
        mock_repo.my_request('GET', AO3_URL, max_seconds=10)

    # waits of 2 and 4 seconds end at 6 seconds. the next one would end at 14
    assert mock_repo.session.request.call_count == 3
    assert clock[0] == 6


def test_my_request_max_seconds_does_not_start_a_requested_pause_it_cannot_finish(mock_repo, clock):
    mock_repo.session.request.return_value = make_response(status_code=429, headers={'retry-after': '300'})

    with pytest.raises(exceptions.OutOfTimeException):
        mock_repo.my_request('GET', AO3_URL, max_seconds=60)

    assert mock_repo.session.request.call_count == 1
    assert clock[0] == 0


def test_my_request_max_seconds_does_not_matter_when_the_request_succeeds_in_time(mock_repo, clock):
    ok = make_response(status_code=200)
    mock_repo.session.request.side_effect = [make_response(status_code=429), make_response(status_code=502), ok]

    assert mock_repo.my_request('GET', AO3_URL, max_seconds=60) is ok


def test_my_request_unlimited_retries_when_max_retries_zero(mock_repo):
    mock_repo.max_retries = 0
    responses = [make_response(status_code=502)] * 5 + [make_response(status_code=200, text='ok')]
    mock_repo.session.request.side_effect = responses

    result = mock_repo.my_request('GET', AO3_URL)

    assert result.status_code == 200
    assert mock_repo.session.request.call_count == 6


def test_my_request_non_ao3_url_does_not_retry_on_5xx(mock_repo):
    mock_repo.session.request.return_value = make_response(status_code=502)

    with pytest.raises(exceptions.InvalidStatusCodeException):
        mock_repo.my_request('GET', NON_AO3_URL)

    assert mock_repo.session.request.call_count == 1

# endregion


# region my_request — 429 handling

@pytest.fixture
def sleep_calls(mock_repo: Repository, monkeypatch: pytest.MonkeyPatch) -> list[float]:
    """Durations of every sleep the repo asks for, in order. Depends on mock_repo so that
    this patch is always applied after (and so replaces) mock_repo's no-op sleep."""
    calls: list[float] = []
    monkeypatch.setattr('ao3downloader.repo.sleep', calls.append)
    return calls


def _read_log(fileops) -> list[dict]:
    with open(fileops.logfile, encoding='utf-8') as f:
        return [json.loads(line) for line in f]


def test_my_request_429_pauses_for_retry_after_header(mock_repo, sleep_calls):
    first = make_response(status_code=429, headers={'retry-after': '7'})
    second = make_response(status_code=200, text='ok')
    mock_repo.session.request.side_effect = [first, second]

    result = mock_repo.my_request('GET', AO3_URL)

    assert result.status_code == 200
    assert 7 in sleep_calls


@pytest.mark.parametrize('headers', [
    None,
    {'retry-after': 'soon'},
    {'retry-after': '0'},
    {'retry-after': '-5'},
], ids=['missing', 'nonnumeric', 'zero', 'negative'])
def test_my_request_429_backs_off_when_retry_after_unusable(mock_repo, sleep_calls, headers):
    """Without a usable retry-after there is no requested pause to honor, so the request
    is retried with backoff (starting from the first backoff step) instead."""
    first = make_response(status_code=429, headers=headers)
    second = make_response(status_code=200)
    mock_repo.session.request.side_effect = [first, second]

    result = mock_repo.my_request('GET', AO3_URL)

    assert result is second
    assert sleep_calls == [mock_repo.get_tmr_delay(0)]


def test_my_request_429_backoff_grows_with_consecutive_429s(mock_repo, sleep_calls):
    count = 5
    responses = [make_response(status_code=429) for _ in range(count)] + [make_response(status_code=200)]
    mock_repo.session.request.side_effect = responses

    mock_repo.my_request('GET', AO3_URL)

    assert sleep_calls == [mock_repo.get_tmr_delay(i) for i in range(count)]
    assert sleep_calls[0] < sleep_calls[-1]


def test_my_request_429_backoff_debug_log_reports_attempt_and_delay(mock_repo, fake_fileops):
    mock_repo.debug = True
    mock_repo.session.request.side_effect = [
        make_response(status_code=429), make_response(status_code=429), make_response(status_code=200)]

    mock_repo.my_request('GET', AO3_URL)

    messages = [entry['message'] for entry in _read_log(fake_fileops)]
    assert messages[:2] == [
        strings.MESSAGE_TOO_MANY_REQUESTS_RETRY.format('GET', 1, mock_repo.get_tmr_delay(0)),
        strings.MESSAGE_TOO_MANY_REQUESTS_RETRY.format('GET', 2, mock_repo.get_tmr_delay(1))]


@pytest.mark.parametrize('count, expected_announcements', [
    (2, 0),
    (3, 1),
    (5, 3),
], ids=['below max delay', 'reaches max delay', 'stays at max delay'])
def test_my_request_429_backoff_is_only_announced_at_max_delay(mock_repo, caplog, count, expected_announcements):
    """Short backoff waits are silent. Once the delay reaches its maximum, every wait is
    announced to the user, followed by a resuming message when it ends."""
    mock_repo.tmr_initial_delay = 1
    mock_repo.tmr_max_delay = 4  # so the delays are 1, 2, 4, 4, 4...
    responses = [make_response(status_code=429) for _ in range(count)] + [make_response(status_code=200)]
    mock_repo.session.request.side_effect = responses

    mock_repo.my_request('GET', AO3_URL)

    messages = caplog.messages
    # only the first line is compared because the rest of the announcement is timestamps
    announcement = strings.MESSAGE_TOO_MANY_REQUESTS_BACKOFF.splitlines()[0].format(mock_repo.tmr_max_delay)
    assert sum(x.startswith(announcement) for x in messages) == expected_announcements
    assert messages.count(strings.MESSAGE_RESUMING) == expected_announcements
    assert len(messages) == expected_announcements * 2  # nothing else was said


def test_my_request_429_backoff_does_not_use_up_max_retries(mock_repo):
    mock_repo.max_retries = 1
    succeeding = make_response(status_code=200)
    # if the 429s counted as retries, the 502 would exceed the limit and raise
    mock_repo.session.request.side_effect = [
        make_response(status_code=429), make_response(status_code=429), make_response(status_code=429),
        make_response(status_code=502), succeeding]

    result = mock_repo.my_request('GET', AO3_URL)

    assert result is succeeding


def test_my_request_429_backoff_is_separate_from_error_retry_backoff(mock_repo, sleep_calls):
    # make the two delay curves differ, so the test still tells them apart while they share values
    mock_repo.tmr_initial_delay = mock_repo.retry_initial_delay * 7
    mock_repo.tmr_max_delay = mock_repo.retry_max_delay * 7
    mock_repo.session.request.side_effect = [
        make_response(status_code=502), make_response(status_code=502),
        make_response(status_code=429), make_response(status_code=429),
        make_response(status_code=200)]

    mock_repo.my_request('GET', AO3_URL)

    # the 429s use their own constants, and start from their own first step rather than continuing the 502s'
    assert sleep_calls == [
        mock_repo.get_delay(0), mock_repo.get_delay(1),
        mock_repo.get_tmr_delay(0), mock_repo.get_tmr_delay(1)]
    assert mock_repo.get_tmr_delay(0) != mock_repo.get_delay(0)


@pytest.mark.parametrize('headers, expected_entries', [
    ({'retry-after': '7'}, 3),  # pause, resume, success
    (None, 2),  # backoff, success
], ids=['retry-after pause', 'backoff'])
def test_my_request_429_wait_is_debug_logged(mock_repo, fake_fileops, headers, expected_entries):
    mock_repo.debug = True
    mock_repo.session.request.side_effect = [
        make_response(status_code=429, headers=headers), make_response(status_code=200)]

    mock_repo.my_request('GET', AO3_URL)

    entries = _read_log(fake_fileops)
    assert len(entries) == expected_entries
    assert all(entry['link'] == AO3_URL and entry['level'] == 'debug' for entry in entries)


def test_my_request_429_wait_is_not_logged_without_debug(mock_repo, fake_fileops):
    mock_repo.debug = False
    mock_repo.session.request.side_effect = [
        make_response(status_code=429), make_response(status_code=429, headers={'retry-after': '7'}),
        make_response(status_code=200)]

    mock_repo.my_request('GET', AO3_URL)

    assert not os.path.exists(fake_fileops.logfile)


def test_my_request_429_with_cloudflare_body_takes_pause_path_not_retry(mock_repo, sleep_calls):
    """A 429 response that also has a cloudflare-looking body should pause (via retry-after),
    not go down the cloudflare retry/raise branch. Verifies the ordering in my_request."""
    first = make_response(
        server='cloudflare',
        status_code=429,
        headers={'retry-after': '42'},
        text='<html><head><title>Just a moment...</title></head></html>')
    second = make_response(status_code=200)
    mock_repo.session.request.side_effect = [first, second]

    result = mock_repo.my_request('GET', AO3_URL)

    assert result.status_code == 200
    # 42 was used as the pause value — so we took the retry-after branch
    assert 42 in sleep_calls

# endregion


# region my_request — cloudflare

def test_my_request_cloudflare_retries_then_raises(mock_repo):
    mock_repo.max_retries = 1
    cf = make_response(
        server='cloudflare', status_code=200,
        text='<html><head><title>Just a moment...</title></head></html>')
    mock_repo.session.request.return_value = cf

    with pytest.raises(exceptions.CloudflareException):
        mock_repo.my_request('GET', AO3_URL)

    assert mock_repo.session.request.call_count == 2


def test_my_request_cloudflare_retries_then_succeeds(mock_repo):
    cf = make_response(
        server='cloudflare', status_code=200,
        text='<html><head><title>Just a moment...</title></head></html>')
    ok = make_response(status_code=200, text='<html><head><title>A Work</title></head></html>')
    mock_repo.session.request.side_effect = [cf, ok]

    result = mock_repo.my_request('GET', AO3_URL)

    assert result is ok

# endregion


# region my_request — exceptions and normalization

def test_my_request_timeout_wraps_as_timeoutexception(mock_repo):
    mock_repo.max_retries = 1
    mock_repo.session.request.side_effect = requests.exceptions.Timeout('boom')

    with pytest.raises(exceptions.TimeoutException) as excinfo:
        mock_repo.my_request('GET', AO3_URL)

    # original Timeout is chained via `raise ... from e`
    assert isinstance(excinfo.value.__cause__, requests.exceptions.Timeout)


def test_my_request_timeout_cuts_off_before_max_retries(mock_repo):
    mock_repo.max_retries = 30
    mock_repo.max_timeouts = 3
    mock_repo.session.request.side_effect = requests.exceptions.Timeout('boom')

    with pytest.raises(exceptions.TimeoutException):
        mock_repo.my_request('GET', AO3_URL)

    # gives up after 3 consecutive timeouts instead of grinding through all 30 retries
    assert mock_repo.session.request.call_count == 3


def test_my_request_timeout_cutoff_applies_with_unlimited_retries(mock_repo):
    mock_repo.max_retries = 0  # unlimited — without the timeout cap this would hang forever
    mock_repo.max_timeouts = 3
    mock_repo.session.request.side_effect = requests.exceptions.Timeout('boom')

    with pytest.raises(exceptions.TimeoutException):
        mock_repo.my_request('GET', AO3_URL)

    assert mock_repo.session.request.call_count == 3


def test_my_request_timeout_streak_resets_on_response(mock_repo):
    mock_repo.max_retries = 30
    mock_repo.max_timeouts = 3
    timeout = requests.exceptions.Timeout('boom')
    interrupting = make_response(status_code=502)
    succeeding = make_response(status_code=200, text='ok')
    # 4 timeouts total, but the 502 response in the middle breaks the streak,
    # so the consecutive-timeout cap of 3 is never reached
    mock_repo.session.request.side_effect = [
        timeout, timeout, interrupting, timeout, timeout, succeeding]

    result = mock_repo.my_request('GET', AO3_URL)

    assert result is succeeding
    assert mock_repo.session.request.call_count == 6


def test_my_request_max_timeouts_zero_disables_cutoff(mock_repo):
    mock_repo.max_retries = 2
    mock_repo.max_timeouts = 0  # early cutoff disabled — behavior governed by max_retries
    mock_repo.session.request.side_effect = requests.exceptions.Timeout('boom')

    with pytest.raises(exceptions.TimeoutException):
        mock_repo.my_request('GET', AO3_URL)

    # attempts 0, 1, 2 → 3 calls before max_retries is exhausted
    assert mock_repo.session.request.call_count == 3


def time_out_every_request(mock_repo, clock: list[float]) -> None:
    """Make every request wait out the full timeout limit before failing."""

    def time_out(*args, **kwargs):
        clock[0] += mock_repo.timeout
        raise requests.exceptions.Timeout('boom')

    mock_repo.session.request.side_effect = time_out


@pytest.mark.parametrize('max_timeouts, expected_requests', [
    (3, 10), # ten 60 second timeouts is the first point at which 600 seconds have passed
    (12, 12), # the timeout limit still applies when it allows more time than the minimum does
])
def test_my_request_min_timeout_seconds_delays_timeout_cutoff(mock_repo, clock, max_timeouts, expected_requests):
    mock_repo.max_retries = 30
    mock_repo.max_timeouts = max_timeouts
    time_out_every_request(mock_repo, clock)

    with pytest.raises(exceptions.TimeoutException):
        mock_repo.my_request('GET', AO3_URL, min_timeout_seconds=600)

    assert mock_repo.session.request.call_count == expected_requests


def test_my_request_min_timeout_seconds_does_not_outlast_max_retries(mock_repo, clock):
    mock_repo.max_retries = 5
    mock_repo.max_timeouts = 3
    time_out_every_request(mock_repo, clock)

    with pytest.raises(exceptions.TimeoutException):
        mock_repo.my_request('GET', AO3_URL, min_timeout_seconds=600)

    assert mock_repo.session.request.call_count == 6


def test_my_request_normalizes_http_to_https_for_ao3(mock_repo):
    mock_repo.session.request.return_value = make_response(status_code=200)

    mock_repo.my_request('GET', 'http://archiveofourown.org/works/123')

    called_url = mock_repo.session.request.call_args[0][1]
    assert called_url == 'https://archiveofourown.org/works/123'


def test_my_request_does_not_normalize_http_for_non_ao3_url(mock_repo):
    mock_repo.session.request.return_value = make_response(status_code=200)

    mock_repo.my_request('GET', 'http://example.com/foo')

    called_url = mock_repo.session.request.call_args[0][1]
    assert called_url == 'http://example.com/foo'

# endregion


# region my_request — side effects

def test_my_request_debug_log_written_on_success(mock_repo, fake_fileops):
    mock_repo.debug = True
    mock_repo.session.request.return_value = make_response(status_code=200)

    mock_repo.my_request('GET', AO3_URL)

    with open(fake_fileops.logfile, encoding='utf-8') as f:
        entry = json.loads(f.readline())
    assert entry['link'] == AO3_URL
    assert entry['level'] == 'debug'
    assert '200' in entry['message']


def test_my_request_extra_wait_sleeps_once_after_success(mock_repo, monkeypatch):
    sleep_calls = []
    monkeypatch.setattr('ao3downloader.repo.sleep', lambda s: sleep_calls.append(s))

    mock_repo.extra_wait = 3
    mock_repo.session.request.return_value = make_response(status_code=200)

    mock_repo.my_request('GET', AO3_URL)

    assert sleep_calls == [3]

# endregion


# region get_delay

@pytest.mark.parametrize('attempt', range(11))
def test_get_delay_is_bounded_by_retry_max_delay(mock_repo, attempt):
    delay = mock_repo.get_delay(attempt)
    assert delay <= Repository.retry_max_delay


@pytest.mark.parametrize('get_delay, max_delay', [
    (Repository.get_delay, Repository.retry_max_delay),
    (Repository.get_tmr_delay, Repository.tmr_max_delay),
], ids=['error retry', '429 backoff'])
def test_get_delay_grows_exponentially_until_cap(mock_repo, get_delay, max_delay):
    delays = [get_delay(mock_repo, i) for i in range(20)]
    # monotonic non-decreasing
    for earlier, later in zip(delays, delays[1:]):
        assert later >= earlier
    # eventually clamped at the maximum
    assert delays[-1] == max_delay

# endregion


# region wrapper smoke tests

def test_get_soup_returns_beautifulsoup(mock_repo):
    mock_repo.session.request.return_value = make_response(
        status_code=200, text='<html><body><p>hello</p></body></html>')

    soup = mock_repo.get_soup(AO3_URL)

    assert isinstance(soup, BeautifulSoup)
    paragraph = soup.find('p')
    assert paragraph is not None
    assert paragraph.text == 'hello'


def test_get_xml_returns_element(mock_repo):
    mock_repo.session.request.return_value = make_response(
        status_code=200, text='<root><child/></root>')

    xml = mock_repo.get_xml(AO3_URL)

    assert isinstance(xml, ET.Element)
    assert xml.tag == 'root'


def test_get_book_returns_bytes(mock_repo):
    mock_repo.session.request.return_value = make_response(
        status_code=200, text='fake-epub-bytes')

    result = mock_repo.get_book(AO3_URL)

    assert result == b'fake-epub-bytes'

# endregion


# region login

def test_login_raises_login_exception_on_invalid_credentials(mock_repo):
    # first GET -> real login page HTML; POST -> response without logged-in body class
    mock_repo.session.request.side_effect = [
        make_response(status_code=200, text=_load_fixture('lockedWorkLoggedOut')),
        make_response(status_code=200, text='<html><body class="logged-out"></body></html>'),
    ]

    with pytest.raises(exceptions.LoginException):
        mock_repo.login('alice', 'bad-password')


def test_login_succeeds_when_logged_in_body_class_present(mock_repo):
    # GET login page uses real AO3 HTML; token is extracted from the real form
    from ao3downloader import parse_soup
    login_html = _load_fixture('lockedWorkLoggedOut')
    expected_token = parse_soup.get_login_token(BeautifulSoup(login_html, 'html.parser'))

    mock_repo.session.request.side_effect = [
        make_response(status_code=200, text=login_html),
        make_response(status_code=200, text='<html><body class="logged-in"></body></html>'),
    ]

    # no exception
    mock_repo.login('alice', 'hunter2')

    post_call = mock_repo.session.request.call_args_list[1]
    method, url = post_call.args[0], post_call.args[1]
    payload = post_call.args[2]
    assert method == 'POST'
    assert url == strings.AO3_LOGIN_URL
    assert payload['authenticity_token'] == expected_token
    assert payload['user[login]'] == 'alice'

# endregion


# region mark_work_as_read

def test_mark_work_as_read_skips_when_token_missing(mock_repo, fake_fileops):
    soup = BeautifulSoup('<html><body></body></html>', 'html.parser')

    mock_repo.mark_work_as_read(soup, AO3_URL)

    # no PATCH issued
    mock_repo.session.request.assert_not_called()
    # log entry written
    with open(fake_fileops.logfile, encoding='utf-8') as f:
        entry = json.loads(f.readline())
    assert entry['success'] is False
    assert '123' in entry['link']


def test_mark_work_as_read_posts_patch_with_token(mock_repo):
    # use the real marked-for-later page as the source of the mark-read form
    from ao3downloader import parse_soup
    soup = BeautifulSoup(_load_fixture('markedForLater'), 'html.parser')
    expected_token = parse_soup.get_mark_read_token(soup)
    mock_repo.session.request.return_value = make_response(status_code=200)

    mock_repo.mark_work_as_read(soup, MARKED_FOR_LATER_URL)

    call = mock_repo.session.request.call_args
    method, url, data = call.args[0], call.args[1], call.args[2]
    assert method == 'PATCH'
    assert url == strings.AO3_MARK_READ_URL.format(MARKED_FOR_LATER_WORK_ID)
    assert data == {'authenticity_token': expected_token}


def test_mark_work_as_read_logs_non_200_response(mock_repo, fake_fileops):
    soup = BeautifulSoup(_load_fixture('markedForLater'), 'html.parser')
    mock_repo.session.request.return_value = make_response(status_code=403)

    mock_repo.mark_work_as_read(soup, MARKED_FOR_LATER_URL)

    with open(fake_fileops.logfile, encoding='utf-8') as f:
        entry = json.loads(f.readline())
    assert entry['success'] is False
    assert '403' in entry['error']

# endregion


# region log_error

def test_log_error_no_op_when_debug_false(mock_repo, fake_fileops):
    mock_repo.debug = False

    mock_repo.log_error(AO3_URL, 'test', RuntimeError('boom'))

    assert not __import__('os').path.exists(fake_fileops.logfile)


def test_log_error_includes_stacktrace_for_non_ao3_exception(mock_repo, fake_fileops):
    mock_repo.debug = True

    try:
        raise RuntimeError('boom')
    except RuntimeError as e:
        mock_repo.log_error(AO3_URL, 'test', e)

    with open(fake_fileops.logfile, encoding='utf-8') as f:
        entry = json.loads(f.readline())
    assert 'stacktrace' in entry
    assert 'RuntimeError' in entry['stacktrace']


def test_log_error_omits_stacktrace_for_ao3_exception(mock_repo, fake_fileops):
    mock_repo.debug = True

    mock_repo.log_error(AO3_URL, 'test', exceptions.LockedException('locked'))

    with open(fake_fileops.logfile, encoding='utf-8') as f:
        entry = json.loads(f.readline())
    assert 'stacktrace' not in entry

# endregion
