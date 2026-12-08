import datetime
import os
from urllib.parse import parse_qs, urlparse

import pytest

import ao3downloader.parse_text as parse_text
from ao3downloader import strings


# region normalize_path_input

@pytest.mark.parametrize('raw, expected', [
    ('/tmp/fics', '/tmp/fics'),
    ('  /tmp/fics  ', '/tmp/fics'),
    ('"/tmp/fics"', '/tmp/fics'),
    ("'/tmp/fics'", '/tmp/fics'),
    ('"C:\\Users\\foo\\fics"', 'C:\\Users\\foo\\fics'),
    ('  "/tmp/fics"  ', '/tmp/fics'),
    ('"/tmp/fics\'', '"/tmp/fics\''),
    ('"/tmp/fics', '"/tmp/fics'),
    ('/tmp/fics"', '/tmp/fics"'),
    ('', ''),
    ('"', '"'),
])
def testnormalize_path_input(raw: str, expected: str) -> None:
    assert parse_text.normalize_path_input(raw) == expected

# endregion


# region get_valid_filename

def test_get_valid_filename_no_directories():
    filename = ['valid filename']
    result = parse_text.get_valid_filename(filename, 50)
    assert result == 'valid filename'


def test_get_valid_filename_one_directory():
    filename = ['valid', 'filename']
    result = parse_text.get_valid_filename(filename, 50)
    assert result == os.path.join('valid', 'filename')


def test_get_valid_filename_multiple_directories():
    filename = ['valid', 'directory', 'structure']
    result = parse_text.get_valid_filename(filename, 50)
    assert result == os.path.join('valid', 'directory', 'structure')


def test_get_valid_filename_one_invalid_directory():
    filename = ['*', 'filename']
    result = parse_text.get_valid_filename(filename, 50)
    assert result == 'filename'


def test_get_valid_filename_multiple_invalid_directories():
    filename = ['*', '*', 'filename']
    result = parse_text.get_valid_filename(filename, 50)
    assert result == 'filename'


def test_get_valid_filename_valid_and_invalid_directories():
    filename = ['valid', '*', 'filename']
    result = parse_text.get_valid_filename(filename, 50)
    assert result == os.path.join('valid', 'filename')


def test_get_valid_filename_empty_directory():
    filename = ['valid', '', 'filename']
    result = parse_text.get_valid_filename(filename, 50)
    assert result == os.path.join('valid', 'filename')


def test_get_valid_filename_empty_string():
    filename = ['']
    result = parse_text.get_valid_filename(filename, 50)
    assert result == ''


def test_get_valid_filename_whitespace():
    filename = ['   ']
    result = parse_text.get_valid_filename(filename, 50)
    assert result == ''


def test_get_valid_filename_invalid_characters():
    filename = ['invalid', r'filename<>:"\|?*.']
    result = parse_text.get_valid_filename(filename, 50)
    assert result == os.path.join('invalid', 'filename')


def test_get_valid_filename_maximum_length():
    filename = ['a' * 100]
    result = parse_text.get_valid_filename(filename, 50)
    assert result == 'a' * 50


def test_get_valid_filename_multiple_directories_maximum_length():
    filename = ['a' * 100, 'b' * 100]
    result = parse_text.get_valid_filename(filename, 50)
    assert result == os.path.join('a' * 50, 'b' * 50)

# endregion


# region get_pinboard_url

def test_get_pinboard_url_no_date():
    url = parse_text.get_pinboard_url('abc123', None)
    assert url == 'https://api.pinboard.in/v1/posts/all?auth_token=abc123'


def test_get_pinboard_url_pads_single_digit_month_and_day():
    url = parse_text.get_pinboard_url('abc123', datetime.datetime(2025, 3, 5))
    assert 'fromdt=2025-03-05T00:00:00Z' in url
    assert 'auth_token=abc123' in url


def test_get_pinboard_url_four_digit_year():
    url = parse_text.get_pinboard_url('tok', datetime.datetime(1999, 12, 31))
    assert 'fromdt=1999-12-31T00:00:00Z' in url


def test_get_pinboard_url_includes_token():
    url = parse_text.get_pinboard_url('my-secret-token', datetime.datetime(2020, 6, 15))
    assert 'auth_token=my-secret-token' in url

# endregion


# region get_file_type

@pytest.mark.parametrize('filetype, expected', [
    ('EPUB', '.epub'),
    ('PDF', '.pdf'),
    ('MOBI', '.mobi'),
    ('AZW3', '.azw3'),
    ('HTML', '.html'),
])
def test_get_file_type_lowercases_and_prefixes_dot(filetype, expected):
    assert parse_text.get_file_type(filetype) == expected

# endregion


# region get_title_from_metadata

def test_get_title_from_metadata_replaces_tokens() -> None:
    metadata = {'worknum': '123', 'title': 'My Work', 'author': 'Someone'}
    result = parse_text.get_title_from_metadata(metadata, '{worknum} {title} - {author}')
    assert result == ['123 My Work - Someone']


def test_get_title_from_metadata_splits_directories() -> None:
    metadata = {'author': 'Someone', 'title': 'My Work'}
    result = parse_text.get_title_from_metadata(metadata, '{author}/{title}')
    assert result == ['Someone', 'My Work']


def test_get_title_from_metadata_leaves_unknown_tokens() -> None:
    result = parse_text.get_title_from_metadata({'title': 'My Work'}, '{title} {foo}')
    assert result == ['My Work {foo}']

# endregion


# region get_download_slug

@pytest.mark.parametrize('title, expected', [
    ('so I open the window to hear sounds of people', 'so_I_open_the_window_to'),
    ('My Aim Is Steady And True', 'My_Aim_Is_Steady_And'),
    ('Permablocking Specific Tags - Site Skin', 'Permablocking_Specific'),
    ('Being An Account of An Abduction, and Its Aftermath', 'Being_An_Account_of_An'),
])
def test_get_download_slug_matches_real_ao3_filenames(title: str, expected: str) -> None:
    # titles of works in the test fixtures, paired with the filenames of the
    # actual download links found on those work pages
    assert parse_text.get_download_slug(title, '123') == expected


@pytest.mark.parametrize('title, expected', [
    ('héllo wörld', 'hello_world'), # transliterated to ascii
    ('a &amp; b', 'a_b'), # html-entity-like sequences removed entirely
    ('Tom & Jerry', 'Tom_Jerry'), # bare ampersand stripped, leftover spaces squashed
    ('some-hyphens_and Under scores', 'some-hyphens_and_Under'), # hyphens and underscores kept
    ('x' * 30, 'x' * 24), # hard cut when there is no word boundary
    ('x' * 24, 'x' * 24), # exactly 24 characters is not truncated
    ('abcdefghij klmnopqrstuvw x', 'abcdefghij_klmnopqrstuvw'), # cut at the boundary, space excluded
])
def test_get_download_slug_cleans_like_ao3(title: str, expected: str) -> None:
    assert parse_text.get_download_slug(title, '123') == expected


@pytest.mark.parametrize('title, expected', [
    ('', 'Work_123'),
    ('!!!', 'Work_123'), # cleans to nothing
    ('ab', 'ab_Work_123'),
])
def test_get_download_slug_short_titles_fall_back_to_work_id(title: str, expected: str) -> None:
    assert parse_text.get_download_slug(title, '123') == expected

# endregion


# region get_download_url

def test_get_download_url_formats_link() -> None:
    result = parse_text.get_download_url('123', 'My_Work', 'EPUB', '1700000000')
    assert result == 'https://archiveofourown.org/downloads/123/My_Work.epub?updated_at=1700000000'

# endregion


# region get_id_search_url

def test_get_id_search_url_searches_for_all_work_numbers() -> None:
    result = parse_text.get_id_search_url(['111', '222', '333'])
    parsed = urlparse(result)
    assert result.startswith(strings.AO3_BASE_URL)
    assert parsed.path == '/works/search'
    assert parse_qs(parsed.query) == {'work_search[query]': ['id:(111 OR 222 OR 333)']}


def test_get_id_search_url_is_not_mistaken_for_a_work_link() -> None:
    """The search link is passed around alongside work links, and contains work numbers."""
    assert not parse_text.is_work(parse_text.get_id_search_url(['111', '222']))

# endregion


# region get_work_number

@pytest.mark.parametrize('link, expected', [
    ('https://archiveofourown.org/works/12345', '12345'),
    ('https://archiveofourown.org/works/12345/', '12345'),
    ('https://archiveofourown.org/works/12345/chapters/67890', '12345'),
    ('https://archiveofourown.org/works/12345?view_adult=true', '12345'),
    ('/works/7', '7'),
])
def test_get_work_number_extracts_digits(link, expected):
    assert parse_text.get_work_number(link) == expected


def test_get_work_number_returns_none_when_missing():
    assert parse_text.get_work_number('https://archiveofourown.org/series/123') is None


def test_get_work_number_returns_none_when_no_digits_after():
    assert parse_text.get_work_number('https://archiveofourown.org/works/abc') is None

# endregion


# region get_series_number

@pytest.mark.parametrize('link, expected', [
    ('https://archiveofourown.org/series/789', '789'),
    ('https://archiveofourown.org/series/789/', '789'),
    ('https://archiveofourown.org/series/789?foo=bar', '789'),
])
def test_get_series_number_extracts_digits(link, expected):
    assert parse_text.get_series_number(link) == expected


def test_get_series_number_returns_none_for_work_url():
    assert parse_text.get_series_number('https://archiveofourown.org/works/123') is None

# endregion


# region is_work / is_series

def test_is_work_true():
    assert parse_text.is_work('https://archiveofourown.org/works/123') is True


def test_is_work_false():
    assert parse_text.is_work('https://archiveofourown.org/series/123') is False


def test_is_series_true():
    assert parse_text.is_series('https://archiveofourown.org/series/123') is True


def test_is_series_false():
    assert parse_text.is_series('https://archiveofourown.org/works/123') is False

# endregion


# region is_subscriptions

@pytest.mark.parametrize('link', [
    'https://archiveofourown.org/users/SomeName/subscriptions',
    'https://archiveofourown.org/users/somename/subscriptions', # casing is irrelevant
    'https://archiveofourown.org/users/SomeName/subscriptions?type=series', # query string
    'https://archiveofourown.org/users/SomeName/subscriptions/', # trailing slash
])
def test_is_subscriptions_true(link):
    assert parse_text.is_subscriptions(link) is True


@pytest.mark.parametrize('link', [
    'https://archiveofourown.org/users/SomeName/bookmarks',
    'https://archiveofourown.org/works/123',
])
def test_is_subscriptions_false(link):
    assert parse_text.is_subscriptions(link) is False

# endregion


# region get_digits_after

def test_get_digits_after_stops_at_non_digit():
    assert parse_text.get_digits_after('/works/', '/works/42abc') == '42'


def test_get_digits_after_returns_none_when_test_absent():
    assert parse_text.get_digits_after('/works/', '/series/42') is None


def test_get_digits_after_returns_none_when_no_digits():
    assert parse_text.get_digits_after('/works/', '/works/abc') is None

# endregion


# region get_next_page

def test_get_next_page_adds_querystring_when_none_present():
    assert parse_text.get_next_page('https://example.com/foo') == 'https://example.com/foo?page=2'


def test_get_next_page_appends_to_existing_querystring():
    assert parse_text.get_next_page('https://example.com/foo?a=1') == 'https://example.com/foo?a=1&page=2'


def test_get_next_page_increments_existing_page_param():
    assert parse_text.get_next_page('https://example.com/foo?page=3') == 'https://example.com/foo?page=4'


def test_get_next_page_handles_9_to_10_boundary():
    # Catches a bug where get_num_from_link returns '1' instead of '9' if digit-range
    # extraction is off-by-one; replacing 'page=9' with 'page=10' should not touch 'page=99'.
    assert parse_text.get_next_page('https://example.com/foo?page=9') == 'https://example.com/foo?page=10'


def test_get_next_page_increments_multi_digit_page():
    assert parse_text.get_next_page('https://example.com/foo?page=99') == 'https://example.com/foo?page=100'

# endregion


# region get_page_number

def test_get_page_number_returns_1_when_no_page_param():
    assert parse_text.get_page_number('https://example.com/foo') == 1


def test_get_page_number_reads_existing_param():
    assert parse_text.get_page_number('https://example.com/foo?page=7') == 7


def test_get_page_number_reads_multi_digit():
    assert parse_text.get_page_number('https://example.com/foo?page=123&a=b') == 123

# endregion


# region chapters

def test_get_total_chapters_basic():
    text = 'Chapters: 3/10 Words: 5000'
    index = text.find('/')
    assert parse_text.get_total_chapters(text, index) == '10'


def test_get_current_chapters_basic():
    text = 'Chapters: 3/10 Words: 5000'
    index = text.find('/')
    assert parse_text.get_current_chapters(text, index) == '3'


def test_get_current_chapters_multi_digit():
    text = 'Chapters: 42/100 Words: 5000'
    index = text.find('/')
    assert parse_text.get_current_chapters(text, index) == '42'


@pytest.mark.parametrize('text, current, total', [
    ('Chapters: 1,024/1,030 Words: 5000', '1024', '1030'),
    ('Chapters: 5/? Words: 5000', '5', ''),
], ids=['thousands separators', 'unknown total'])
def test_get_chapters_keeps_only_digits(text, current, total):
    # the counts are compared to each other and converted to numbers, so both have to be
    # plain digits, and an unknown total has to differ from every possible current count
    index = text.find('/')
    assert parse_text.get_current_chapters(text, index) == current
    assert parse_text.get_total_chapters(text, index) == total


def test_get_current_chapters_handles_index_0():
    # No characters before index 0, so we get an empty string back.
    assert parse_text.get_current_chapters('/10', 0) == ''

# endregion


# region get_iso_date

@pytest.mark.parametrize('text, expected', [
    ('09 Jun 2025', '2025-06-09'),
    ('9 Jun 2025', '2025-06-09'),
    ('31 Dec 1999', '1999-12-31'),
    ('  09 Jun\n2025  ', '2025-06-09'),
], ids=['zero-padded day', 'single-digit day', 'end of year', 'extra whitespace'])
def test_get_iso_date_converts_blurb_dates(text: str, expected: str):
    assert parse_text.get_iso_date(text) == expected


@pytest.mark.parametrize('month', range(1, 13))
def test_get_iso_date_handles_every_month(month: int):
    # strftime produces the same english month abbreviations ao3 uses
    date = datetime.date(2020, month, 15)
    assert parse_text.get_iso_date(date.strftime('%d %b %Y')) == date.strftime('%Y-%m-%d')


@pytest.mark.parametrize('text', [
    '',
    '09 Foo 2025',
    'Jun 2025',
    '09 Jun 25',
    '2025-06-09',
    '3 days ago',
], ids=['empty', 'unknown month', 'missing day', 'two-digit year', 'already iso', 'relative date'])
def test_get_iso_date_returns_empty_for_unexpected_formats(text: str):
    assert parse_text.get_iso_date(text) == ''

# endregion


# region reading history

# reproduces the whitespace of the real viewed heading element
VIEWED_HEADING = ('Last visited: 10 Jul 2026\n\n          (Latest version.)'
                  '\n\n          Visited 6 times\n\n          (Marked for Later.)')


def test_get_last_visited_extracts_date():
    assert parse_text.get_last_visited(VIEWED_HEADING) == '10 Jul 2026'


def test_get_last_visited_returns_empty_when_absent():
    assert parse_text.get_last_visited('') == ''


def test_get_times_visited_multiple():
    assert parse_text.get_times_visited(VIEWED_HEADING) == '6'


def test_get_times_visited_once():
    text = 'Last visited: 09 Jul 2026 (Update available.) Visited once (Marked for Later.)'
    assert parse_text.get_times_visited(text) == '1'


def test_get_times_visited_returns_empty_when_absent():
    assert parse_text.get_times_visited('') == ''

# endregion


# region get_payload

def test_get_payload_contains_expected_fields():
    payload = parse_text.get_payload('alice', 'hunter2', 'csrf-token')
    assert payload == {
        'user[login]': 'alice',
        'user[password]': 'hunter2',
        'user[remember_me]': '1',
        'authenticity_token': 'csrf-token',
    }

# endregion


# region get_title_dict

def test_get_title_dict_deduplicates_by_link():
    logs = [
        {'link': 'https://a/works/1', 'title': 'First'},
        {'link': 'https://a/works/1', 'title': 'Second'},
    ]
    result = parse_text.get_title_dict(logs)
    assert result == {'https://a/works/1': ['First']}


def test_get_title_dict_wraps_non_list_title_in_list():
    logs = [{'link': 'https://a/works/1', 'title': 'solo'}]
    result = parse_text.get_title_dict(logs)
    assert result == {'https://a/works/1': ['solo']}


def test_get_title_dict_preserves_list_titles():
    logs = [{'link': 'https://a/works/1', 'title': ['a', 'b']}]
    result = parse_text.get_title_dict(logs)
    assert result == {'https://a/works/1': ['a', 'b']}


def test_get_title_dict_ignores_entries_without_title_or_link():
    logs = [
        {'link': 'https://a/works/1'},
        {'title': 'orphan'},
        {'link': 'https://a/works/2', 'title': 'kept'},
    ]
    result = parse_text.get_title_dict(logs)
    assert result == {'https://a/works/2': ['kept']}

# endregion


# region get_unsuccessful_downloads

def test_get_unsuccessful_downloads_deduplicates():
    logs = [
        {'link': 'https://a/works/1', 'success': False},
        {'link': 'https://a/works/1', 'success': False},
        {'link': 'https://a/works/2', 'success': False},
    ]
    assert parse_text.get_unsuccessful_downloads(logs) == [
        'https://a/works/1', 'https://a/works/2',
    ]


def test_get_unsuccessful_downloads_ignores_success_entries():
    logs = [
        {'link': 'https://a/works/1', 'success': True},
        {'link': 'https://a/works/2', 'success': False},
    ]
    assert parse_text.get_unsuccessful_downloads(logs) == ['https://a/works/2']


def test_get_unsuccessful_downloads_ignores_entries_without_success_field():
    logs = [
        {'link': 'https://a/works/1'},
        {'link': 'https://a/works/2', 'success': False},
    ]
    assert parse_text.get_unsuccessful_downloads(logs) == ['https://a/works/2']


def test_get_unsuccessful_downloads_empty_list():
    assert parse_text.get_unsuccessful_downloads([]) == []

# endregion
