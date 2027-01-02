"""Tests for ao3downloader.ao3.Ao3 class."""

import os
import re
from contextlib import contextmanager
from typing import Callable, Collection, Iterator
from unittest.mock import MagicMock, patch
from urllib.parse import parse_qs, urlparse

import pytest
from bs4 import BeautifulSoup

from ao3downloader import exceptions, parse_soup, parse_text, strings
from ao3downloader.ao3 import Ao3
from ao3downloader.fileio import FileOps
from ao3downloader.repo import Repository


WORK_URL = 'https://archiveofourown.org/works/123'
ENTIRE_WORK_URL = parse_text.get_entire_work_url(WORK_URL)
SERIES_URL = 'https://archiveofourown.org/series/456'
LISTING_URL = 'https://archiveofourown.org/users/test/bookmarks'


def make_ao3(
    filetypes: list[str] | None = None,
    pages: int = 0,
    series: bool = False,
    images: bool = False,
    mark: bool = False,
    debug: bool = False,
    workskins: bool = False,
    id_search: bool = False,
    pattern: str | None = None,
) -> tuple[Ao3, MagicMock, MagicMock]:
    """Create an Ao3 instance with mocked dependencies.
    Returns (ao3, repo_mock, fileops_mock).
    Looking works up by id is off unless requested, so that tests which aren't
    about it don't have to account for the extra request."""
    repo = MagicMock(spec=Repository)
    fileops = MagicMock(spec=FileOps)
    ini_booleans = {strings.INI_DEBUG_LOGGING: debug, strings.INI_LOG_WORKSKINS: workskins,
                    strings.INI_USE_ID_SEARCH: id_search}
    fileops.get_ini_value_boolean.side_effect = lambda key, fallback: ini_booleans.get(key, fallback)
    # return the default value for other ini reads (e.g. filename length)
    fileops.get_ini_value.side_effect = (
        lambda key, fallback, raw=False: pattern if pattern and key == strings.INI_NAME_PATTERN else fallback)
    fileops.get_ini_value_integer.side_effect = lambda key, fallback: fallback
    ao3 = Ao3(repo=repo, fileops=fileops, filetypes=filetypes or ['EPUB'],
              pages=pages, series=series, images=images, mark=mark)
    return ao3, repo, fileops


def get_soup_from_fixture(filename: str) -> BeautifulSoup:
    fixture_path = os.path.join(os.path.dirname(__file__), 'fixtures', filename + '.html')
    with open(fixture_path) as f:
        return BeautifulSoup(f.read(), 'html.parser')


@contextmanager
def try_download_patches() -> Iterator[None]:
    """Patches proceed() and parse functions for try_download's main flow."""
    with patch.object(Ao3, 'proceed', side_effect=lambda soup: soup), \
         patch('ao3downloader.parse_soup.get_title', return_value=['My Work']), \
         patch('ao3downloader.parse_soup.get_download_link', return_value='https://ao3.org/dl/work.epub'), \
         patch('ao3downloader.parse_soup.has_custom_skin', return_value=False), \
         patch('ao3downloader.parse_text.get_valid_filename', return_value='My Work'), \
         patch('ao3downloader.parse_text.get_file_type', return_value='.epub'):
        yield


# region proceed() — locked/deleted/explicit gate
# Uses real fixture HTML to test the integration with parse_soup.

def test_proceed_locked_raises() -> None:
    ao3, _, _ = make_ao3()
    soup = get_soup_from_fixture('lockedWorkLoggedOut')
    with pytest.raises(exceptions.LockedException, match=strings.ERROR_LOCKED):
        ao3.proceed(soup)


def test_proceed_deleted_raises() -> None:
    ao3, _, _ = make_ao3()
    soup = get_soup_from_fixture('deletedWork')
    with pytest.raises(exceptions.DeletedException, match=strings.ERROR_DELETED):
        ao3.proceed(soup)


def test_proceed_hidden_raises() -> None:
    ao3, _, _ = make_ao3()
    soup = get_soup_from_fixture('hiddenWork')
    with pytest.raises(exceptions.HiddenException, match=strings.ERROR_HIDDEN):
        ao3.proceed(soup)


def test_proceed_explicit_follows_proceed_link() -> None:
    ao3, repo, _ = make_ao3()
    soup = get_soup_from_fixture('explicitWorkLoggedOut')
    new_soup = MagicMock()
    repo.get_soup.return_value = new_soup

    result = ao3.proceed(soup)

    repo.get_soup.assert_called_once_with('https://archiveofourown.org/works/35369560?view_adult=true')
    assert result is new_soup


def test_proceed_normal_returns_soup_unchanged() -> None:
    ao3, repo, _ = make_ao3()
    soup = get_soup_from_fixture('unlockedWork')

    result = ao3.proceed(soup)

    assert result is soup
    repo.get_soup.assert_not_called()


def test_proceed_locked_checked_before_deleted() -> None:
    """If both conditions match, locked takes priority over deleted."""
    ao3, _, _ = make_ao3()
    with patch('ao3downloader.parse_soup.is_locked', return_value=True), \
         patch('ao3downloader.parse_soup.is_deleted', return_value=True):
        with pytest.raises(exceptions.LockedException):
            ao3.proceed(MagicMock())

# endregion

# region try_download() — core download logic

def test_try_download_happy_path() -> None:
    ao3, repo, fileops = make_ao3(filetypes=['EPUB'])
    repo.get_book.return_value = b'epub content'

    with try_download_patches():
        log: dict[str, object] = {}
        ao3.try_download(WORK_URL, log)

    fileops.save_bytes.assert_called_once_with('My Work.epub', b'epub content')
    assert log['title'] == ['My Work']
    # the workskin log field is only included when the ini toggle is enabled
    assert 'workskin' not in log


def test_try_download_logs_workskin_when_enabled() -> None:
    ao3, repo, _ = make_ao3(workskins=True)
    repo.get_book.return_value = b'epub content'

    with try_download_patches():
        with patch('ao3downloader.parse_soup.has_custom_skin', return_value=True):
            log: dict[str, object] = {}
            ao3.try_download(WORK_URL, log)

    assert log['workskin'] is True


def test_try_download_multiple_filetypes() -> None:
    ao3, repo, fileops = make_ao3(filetypes=['EPUB', 'PDF'])
    repo.get_book.return_value = b'content'

    with try_download_patches():
        with patch('ao3downloader.parse_text.get_file_type', side_effect=['.epub', '.pdf']):
            ao3.try_download(WORK_URL, {})

    assert fileops.save_bytes.call_count == 2
    fileops.save_bytes.assert_any_call('My Work.epub', b'content')
    fileops.save_bytes.assert_any_call('My Work.pdf', b'content')


def test_try_download_with_work_soup_skips_listing_and_page_fetch() -> None:
    """A caller that already has the work page shouldn't pay for it again,
    and the listing has nothing left to offer."""
    ao3, repo, fileops = make_ao3()
    repo.get_book.return_value = b'content'

    with try_download_patches():
        ao3.try_download(WORK_URL, {}, get_blurb_listing_soup(), MagicMock())

    repo.get_soup.assert_not_called()
    repo.get_book_response.assert_not_called()
    fileops.save_bytes.assert_called_once_with('My Work.epub', b'content')


def test_try_download_images() -> None:
    ao3, repo, fileops = make_ao3(images=True)
    repo.get_book.side_effect = [b'epub', b'img1data', b'img2data']

    with try_download_patches():
        with patch('ao3downloader.parse_soup.get_image_links',
                   return_value=['https://example.com/img1.png', 'https://example.com/img2.jpg']):
            ao3.try_download(WORK_URL, {})

    assert fileops.save_bytes.call_count == 3  # work file + 2 images
    fileops.save_bytes.assert_any_call(os.path.join('images', 'My Work img000.png'), b'img1data')
    fileops.save_bytes.assert_any_call(os.path.join('images', 'My Work img001.jpg'), b'img2data')


@pytest.mark.parametrize('link', [WORK_URL, WORK_URL + '/chapters/456'], ids=['work link', 'chapter link'])
def test_try_download_images_requests_entire_work(link: str) -> None:
    """The work page only shows one chapter of a multi-chapter work unless it is asked for all
    of them, and images are read from the page."""
    ao3, repo, _ = make_ao3(images=True)
    repo.get_book.return_value = b'content'

    with try_download_patches():
        ao3.try_download(link, {})

    repo.get_soup.assert_called_once_with(ENTIRE_WORK_URL)


def test_try_download_image_error_does_not_abort() -> None:
    """A failed image download is logged but doesn't stop remaining images."""
    ao3, repo, fileops = make_ao3(images=True)
    # First call: epub download. Second: img1 fails. Third: img2 succeeds.
    repo.get_book.side_effect = [b'epub', Exception('network error'), b'img2data']

    with try_download_patches():
        with patch('ao3downloader.parse_soup.get_image_links',
                   return_value=['https://example.com/img1.png', 'https://example.com/img2.jpg']):
            ao3.try_download(WORK_URL, {})

    # img2 saved with counter=0 because img1's failure didn't increment counter
    fileops.save_bytes.assert_any_call(os.path.join('images', 'My Work img000.jpg'), b'img2data')
    # Error logged for the failed image
    error_log_calls = [c for c in fileops.write_log.call_args_list
                       if c[0][0].get('message') == strings.ERROR_IMAGE]
    assert len(error_log_calls) == 1


def test_try_download_image_relative_url_skipped() -> None:
    """A relative URL (starting with /) is skipped but remaining images are still downloaded."""
    ao3, repo, fileops = make_ao3(images=True)
    repo.get_book.side_effect = [b'epub', b'img1data', b'img3data']

    with try_download_patches():
        with patch('ao3downloader.parse_soup.get_image_links',
                   return_value=['https://example.com/img1.png',
                                 '/relative/path.png',
                                 'https://example.com/img3.png']):
            ao3.try_download(WORK_URL, {})

    # epub + img1 + img3; the relative URL is skipped
    assert repo.get_book.call_count == 3
    fileops.save_bytes.assert_any_call(os.path.join('images', 'My Work img000.png'), b'img1data')
    fileops.save_bytes.assert_any_call(os.path.join('images', 'My Work img001.png'), b'img3data')


def test_try_download_image_url_query_params_stripped() -> None:
    """Query params in image URL don't pollute the file extension."""
    ao3, repo, fileops = make_ao3(images=True)
    repo.get_book.side_effect = [b'epub', b'imgdata']

    with try_download_patches():
        with patch('ao3downloader.parse_soup.get_image_links',
                   return_value=['https://example.com/img.png?token=abc123']):
            ao3.try_download(WORK_URL, {})

    fileops.save_bytes.assert_any_call(os.path.join('images', 'My Work img000.png'), b'imgdata')


def test_try_download_mark_as_read() -> None:
    ao3, repo, _ = make_ao3(mark=True)
    repo.get_book.return_value = b'content'
    soup = MagicMock()
    repo.get_soup.return_value = soup

    with try_download_patches():
        ao3.try_download(WORK_URL, {})

    repo.mark_work_as_read.assert_called_once_with(soup, WORK_URL)


def test_try_download_mark_not_called_when_disabled() -> None:
    ao3, repo, _ = make_ao3(mark=False)
    repo.get_book.return_value = b'content'

    with try_download_patches():
        ao3.try_download(WORK_URL, {})

    repo.mark_work_as_read.assert_not_called()


def test_try_download_images_not_fetched_when_disabled() -> None:
    ao3, repo, _ = make_ao3(images=False)
    repo.get_book.return_value = b'content'

    with try_download_patches():
        with patch('ao3downloader.parse_soup.get_image_links') as mock_img:
            ao3.try_download(WORK_URL, {})

    mock_img.assert_not_called()

# endregion

# region try_download_from_blurb() — constructed download links

# synthetic listing page so that expected values stay deterministic
# (real listing fixtures change content when they are refreshed from ao3)
BLURB_LISTING_HTML = '''
<ol class="index group">
  <li class="work blurb group work-123">
    <div class="header module">
      <!-- updated_at=1700000000 -->
      <h4 class="heading">
        <a href="/works/123">My Work</a> by <a rel="author" href="/users/someone">someone</a>
      </h4>
      <h5 class="fandoms heading"><a class="tag" href="/tags/f">Fandom One</a></h5>
      <p class="datetime">14 Nov 2023</p>
    </div>
    <ul class="tags commas">
      <li class="warnings"><strong><a class="tag">No Archive Warnings Apply</a></strong></li>
      <li class="relationships"><a class="tag">A/B</a></li>
    </ul>
    <dl class="stats">
      <dd class="language">English</dd>
      <dd class="words">1,234</dd>
      <dd class="chapters">3/3</dd>
    </dl>
  </li>
</ol>
'''

CONSTRUCTED_EPUB_URL = 'https://archiveofourown.org/downloads/123/My_Work.epub?updated_at=1700000000'


def get_blurb_listing_soup(html: str = BLURB_LISTING_HTML) -> BeautifulSoup:
    return BeautifulSoup(html, 'html.parser')


def make_download_response(
    status: int = 200,
    url: str = CONSTRUCTED_EPUB_URL,
    content_type: str = 'application/epub+zip',
    content: bytes = b'book',
) -> MagicMock:
    response = MagicMock()
    response.status_code = status
    response.url = url
    response.headers = {'Content-Type': content_type}
    response.content = content
    return response


def test_try_download_from_blurb_happy_path() -> None:
    ao3, repo, fileops = make_ao3(filetypes=['EPUB'])
    repo.get_book_response.return_value = make_download_response()

    log: dict[str, object] = {}
    ao3.try_download(WORK_URL, log, get_blurb_listing_soup())

    repo.get_soup.assert_not_called()
    repo.get_book.assert_not_called()
    repo.get_book_response.assert_called_once_with(CONSTRUCTED_EPUB_URL)
    fileops.save_bytes.assert_called_once_with('123 My Work - someone.epub', b'book')
    assert log['title'] == ['123 My Work - someone']
    assert 'workskin' not in log


def test_try_download_from_blurb_multiple_filetypes() -> None:
    ao3, repo, fileops = make_ao3(filetypes=['EPUB', 'PDF'])
    repo.get_book_response.return_value = make_download_response()

    ao3.try_download(WORK_URL, {}, get_blurb_listing_soup())

    repo.get_book_response.assert_any_call(CONSTRUCTED_EPUB_URL)
    repo.get_book_response.assert_any_call(CONSTRUCTED_EPUB_URL.replace('.epub', '.pdf'))
    fileops.save_bytes.assert_any_call('123 My Work - someone.epub', b'book')
    fileops.save_bytes.assert_any_call('123 My Work - someone.pdf', b'book')


@pytest.mark.parametrize('ao3_kwargs', [
    {'workskins': True},
    {'images': True},
    {'mark': True},
], ids=['workskins enabled', 'images enabled', 'mark enabled'])
def test_try_download_from_blurb_gate_falls_back_to_work_page(ao3_kwargs: dict) -> None:
    ao3, repo, _ = make_ao3(**ao3_kwargs)
    repo.get_book.return_value = b'content'

    with try_download_patches():
        ao3.try_download(WORK_URL, {}, get_blurb_listing_soup())

    repo.get_book_response.assert_not_called()
    repo.get_soup.assert_called_once_with(ENTIRE_WORK_URL if ao3.images else WORK_URL)


def test_try_download_from_blurb_no_blurb_falls_back_to_work_page() -> None:
    ao3, repo, _ = make_ao3()
    repo.get_book.return_value = b'content'
    listing_soup = get_blurb_listing_soup('<ol class="index group"></ol>')

    with try_download_patches():
        ao3.try_download(WORK_URL, {}, listing_soup)

    repo.get_book_response.assert_not_called()
    repo.get_soup.assert_called_once_with(WORK_URL)


def test_try_download_from_blurb_no_timestamp_falls_back_to_work_page() -> None:
    """Blurbs without the updated_at comment (e.g. subscriptions pages) cannot
    be used to construct download links."""
    ao3, repo, _ = make_ao3()
    repo.get_book.return_value = b'content'
    listing_soup = get_blurb_listing_soup(BLURB_LISTING_HTML.replace('<!-- updated_at=1700000000 -->', ''))

    with try_download_patches():
        ao3.try_download(WORK_URL, {}, listing_soup)

    repo.get_book_response.assert_not_called()
    repo.get_soup.assert_called_once_with(WORK_URL)


@pytest.mark.parametrize('token', strings.AO3_WORK_PAGE_ONLY_TOKENS)
def test_try_download_from_blurb_work_page_only_token_falls_back_to_work_page(token: str) -> None:
    """Filename patterns using tokens that blurbs can't reliably provide require the work page."""
    ao3, repo, _ = make_ao3(pattern=f'{{worknum}} {{{token}}}')
    repo.get_book.return_value = b'content'

    with try_download_patches():
        ao3.try_download(WORK_URL, {}, get_blurb_listing_soup())

    repo.get_book_response.assert_not_called()
    repo.get_soup.assert_called_once_with(WORK_URL)


def test_try_download_from_blurb_does_not_need_blurb_datetime() -> None:
    """The date shown on a blurb isn't used for anything, so a blurb without one is still usable."""
    ao3, repo, _ = make_ao3(filetypes=['EPUB'])
    repo.get_book_response.return_value = make_download_response()
    listing_soup = get_blurb_listing_soup(BLURB_LISTING_HTML.replace('<p class="datetime">14 Nov 2023</p>', ''))

    ao3.try_download(WORK_URL, {}, listing_soup)

    repo.get_soup.assert_not_called()


@pytest.mark.parametrize('response_kwargs', [
    {'status': 404},
    {'content_type': 'text/html; charset=utf-8'},
    {'url': 'https://archiveofourown.org/users/login'},
], ids=['error status', 'html content type', 'redirected away'])
def test_try_download_from_blurb_invalid_response_falls_back_to_work_page(response_kwargs: dict) -> None:
    """Constructed links skip the work page checks for locked/deleted/hidden works,
    so a response that isn't the requested file must trigger the work page flow
    (which raises the appropriate exceptions)."""
    ao3, repo, _ = make_ao3()
    repo.get_book_response.return_value = make_download_response(**response_kwargs)
    repo.get_book.return_value = b'content'

    with try_download_patches():
        ao3.try_download(WORK_URL, {}, get_blurb_listing_soup())

    repo.get_book_response.assert_called_once()
    repo.get_soup.assert_called_once_with(WORK_URL)


def test_try_download_from_blurb_html_filetype_accepts_html_content_type() -> None:
    ao3, repo, fileops = make_ao3(filetypes=['HTML'])
    url = CONSTRUCTED_EPUB_URL.replace('.epub', '.html')
    repo.get_book_response.return_value = make_download_response(url=url, content_type='text/html; charset=utf-8')

    ao3.try_download(WORK_URL, {}, get_blurb_listing_soup())

    repo.get_soup.assert_not_called()
    fileops.save_bytes.assert_called_once_with('123 My Work - someone.html', b'book')


def test_try_download_from_blurb_partial_save_falls_back_to_work_page() -> None:
    """If a later filetype fails validation after an earlier one was saved, the work
    page flow re-downloads everything and overwrites the earlier file."""
    ao3, repo, fileops = make_ao3(filetypes=['EPUB', 'PDF'])
    repo.get_book_response.side_effect = [make_download_response(), make_download_response(status=404)]
    repo.get_book.return_value = b'content'

    with try_download_patches():
        ao3.try_download(WORK_URL, {}, get_blurb_listing_soup())

    assert repo.get_book_response.call_count == 2
    repo.get_soup.assert_called_once_with(WORK_URL)
    assert repo.get_book.call_count == 2  # both filetypes re-downloaded via the work page

# endregion

# region download_work() — try/except/else control flow

def test_download_work_success_logs() -> None:
    ao3, _, fileops = make_ao3()
    with patch.object(Ao3, Ao3.try_download.__name__):
        log: dict[str, object] = {}
        ao3.download_work(WORK_URL, log)

    assert log['link'] == WORK_URL
    assert log['success'] is True
    fileops.write_log.assert_called_once_with(log)


def test_download_work_exception_logs_error() -> None:
    ao3, _, fileops = make_ao3()
    with patch.object(Ao3, 'try_download', side_effect=exceptions.DeletedException('Deleted')):
        log: dict[str, object] = {}
        ao3.download_work(WORK_URL, log)

    assert log['success'] is False
    assert log['error'] == 'Deleted'
    fileops.write_log.assert_called_once()


def test_download_work_generic_exception_includes_stacktrace() -> None:
    ao3, _, _ = make_ao3()
    with patch.object(Ao3, 'try_download', side_effect=ValueError('unexpected')):
        log: dict[str, object] = {}
        ao3.download_work(WORK_URL, log)

    assert 'stacktrace' in log
    assert 'ValueError' in str(log['stacktrace'])


def test_download_work_ao3_exception_no_stacktrace() -> None:
    ao3, _, _ = make_ao3()
    with patch.object(Ao3, 'try_download', side_effect=exceptions.LockedException('Locked')):
        log: dict[str, object] = {}
        ao3.download_work(WORK_URL, log)

    assert 'stacktrace' not in log

# endregion

# region update_work() — chapter count check

def make_chapters_listing_soup(chapters: str) -> BeautifulSoup:
    """Listing whose blurb shows the given chapter text (e.g. '3/?')."""
    return get_blurb_listing_soup(BLURB_LISTING_HTML.replace('3/3', chapters))


@contextmanager
def work_page_chapters(repo: MagicMock, chapters: str) -> Iterator[None]:
    """Makes the work page report the given chapter text, and patches the rest of the work page flow."""
    repo.get_soup.return_value = BeautifulSoup(
        f'<dl class="stats"><dd class="chapters">{chapters}</dd></dl>', 'html.parser')
    with try_download_patches():
        yield


@pytest.mark.parametrize('page_chapters', ['5/?', '3/10'], ids=['same chapter count', 'fewer chapters'])
def test_update_work_page_no_update(page_chapters: str) -> None:
    """Without a listing the work page decides, and an unchanged work is neither saved nor logged."""
    ao3, repo, fileops = make_ao3()

    with work_page_chapters(repo, page_chapters):
        ao3.update_work(WORK_URL, {}, 5)

    repo.get_soup.assert_called_once_with(WORK_URL)
    fileops.save_bytes.assert_not_called()
    fileops.write_log.assert_not_called()


def test_update_work_page_update_available_fetches_page_once() -> None:
    """The page fetched for the check is reused for the download."""
    ao3, repo, fileops = make_ao3()
    repo.get_book.return_value = b'content'

    with work_page_chapters(repo, '10/?'):
        log: dict[str, object] = {}
        ao3.update_work(WORK_URL, log, 5)

    repo.get_soup.assert_called_once_with(WORK_URL)
    fileops.save_bytes.assert_called_once()
    assert log['success'] is True


@pytest.mark.parametrize('blurb_chapters', ['5/?', '3/10'], ids=['same chapter count', 'fewer chapters'])
def test_update_work_blurb_no_update_makes_no_requests(blurb_chapters: str) -> None:
    ao3, repo, fileops = make_ao3()

    ao3.update_work(WORK_URL, {}, 5, make_chapters_listing_soup(blurb_chapters))

    repo.get_soup.assert_not_called()
    repo.get_book_response.assert_not_called()
    fileops.save_bytes.assert_not_called()
    fileops.write_log.assert_not_called()


def test_update_work_blurb_update_available_downloads_from_blurb() -> None:
    ao3, repo, fileops = make_ao3(filetypes=['EPUB'])
    repo.get_book_response.return_value = make_download_response()

    log: dict[str, object] = {}
    ao3.update_work(WORK_URL, log, 5, make_chapters_listing_soup('10/?'))

    repo.get_soup.assert_not_called()
    repo.get_book_response.assert_called_once_with(CONSTRUCTED_EPUB_URL)
    fileops.save_bytes.assert_called_once_with('123 My Work - someone.epub', b'book')
    assert log['success'] is True


def test_update_work_blurb_update_available_blurb_download_not_possible() -> None:
    """The blurb still answers the chapter question when the download itself needs the
    work page, and the work page is only fetched once."""
    ao3, repo, fileops = make_ao3(workskins=True)
    repo.get_book.return_value = b'content'

    with try_download_patches():
        ao3.update_work(WORK_URL, {}, 5, make_chapters_listing_soup('10/?'))

    repo.get_soup.assert_called_once_with(WORK_URL)
    repo.get_book_response.assert_not_called()
    fileops.save_bytes.assert_called_once()


@pytest.mark.parametrize('listing_html', [
    '<ol class="index group"></ol>',
    BLURB_LISTING_HTML.replace('<dd class="chapters">3/3</dd>', ''),
], ids=['work missing from listing', 'blurb has no chapter count'])
def test_update_work_unusable_blurb_checks_work_page(listing_html: str) -> None:
    ao3, repo, fileops = make_ao3()

    with work_page_chapters(repo, '5/?'):
        ao3.update_work(WORK_URL, {}, 5, get_blurb_listing_soup(listing_html))

    repo.get_soup.assert_called_once_with(WORK_URL)
    fileops.save_bytes.assert_not_called()


def test_update_work_check_failure_is_logged() -> None:
    """Errors from the work page (e.g. a deleted work) are logged against the work."""
    ao3, repo, fileops = make_ao3()
    repo.get_soup.side_effect = exceptions.DeletedException('Deleted')

    log: dict[str, object] = {}
    ao3.update_work(WORK_URL, log, 5)

    assert log == {'link': WORK_URL, 'error': 'Deleted', 'success': False}
    fileops.write_log.assert_called_once_with(log)

# endregion

# region log_error() — stacktrace inclusion

def test_log_error_ao3_exception_no_stacktrace() -> None:
    ao3, _, fileops = make_ao3()
    log: dict[str, object] = {}
    ao3.log_error(log, exceptions.LockedException('test'))

    assert log == {'error': 'test', 'success': False}
    fileops.write_log.assert_called_once_with(log)


def test_log_error_generic_exception_includes_stacktrace() -> None:
    ao3, _, _ = make_ao3()
    log: dict[str, object] = {}
    try:
        raise ValueError('boom')
    except ValueError as e:
        ao3.log_error(log, e)

    assert log['error'] == 'boom'
    assert log['success'] is False
    assert 'ValueError' in str(log['stacktrace'])
    assert 'boom' in str(log['stacktrace'])


def test_log_error_preserves_existing_log_keys() -> None:
    ao3, _, _ = make_ao3()
    log: dict[str, object] = {'link': WORK_URL, 'title': ['My Work']}
    ao3.log_error(log, exceptions.DeletedException('gone'))

    assert log['link'] == WORK_URL
    assert log['title'] == ['My Work']
    assert log['error'] == 'gone'
    assert log['success'] is False

# endregion

# region download_recursive() — dispatch and deduplication

def test_download_recursive_work_link() -> None:
    ao3, _, _ = make_ao3()
    with patch('ao3downloader.parse_text.is_work', return_value=True), \
         patch.object(Ao3, 'download_work') as mock_dl:
        ao3.download_recursive(WORK_URL, {}, [])

    assert mock_dl.call_args is not None
    args = mock_dl.call_args[0]
    assert args[0] == WORK_URL


def test_download_recursive_series_link() -> None:
    ao3, _, _ = make_ao3()
    with patch('ao3downloader.parse_text.is_work', return_value=False), \
         patch('ao3downloader.parse_text.is_series', return_value=True), \
         patch.object(Ao3, 'download_series') as mock_ds:
        ao3.download_recursive(SERIES_URL, {}, [])

    assert mock_ds.call_args is not None
    args = mock_ds.call_args[0]
    assert args[0] == SERIES_URL


def test_download_recursive_already_visited() -> None:
    ao3, _, _ = make_ao3()
    with patch('ao3downloader.parse_text.is_work') as mock_is_work:
        ao3.download_recursive(WORK_URL, {}, [WORK_URL])

    mock_is_work.assert_not_called()


def test_download_recursive_adds_to_visited() -> None:
    ao3, _, _ = make_ao3()
    visited: list[str] = []
    with patch('ao3downloader.parse_text.is_work', return_value=True), \
         patch.object(Ao3, 'download_work'):
        ao3.download_recursive(WORK_URL, {}, visited)

    assert WORK_URL in visited


def test_download_recursive_invalid_link() -> None:
    ao3, _, _ = make_ao3()
    with patch('ao3downloader.parse_text.is_work', return_value=False), \
         patch('ao3downloader.parse_text.is_series', return_value=False):
        with pytest.raises(exceptions.InvalidLinkException):
            ao3.download_recursive('https://example.com/fic/123', {}, [])


def test_download_recursive_listing_paginates() -> None:
    ao3, repo, _ = make_ao3()
    work1 = 'https://archiveofourown.org/works/111'
    work2 = 'https://archiveofourown.org/works/222'
    page2 = LISTING_URL + '?page=2'

    with patch('ao3downloader.parse_text.is_work', side_effect=lambda url: '/works/' in url), \
         patch('ao3downloader.parse_text.is_series', return_value=False), \
         patch('ao3downloader.parse_soup.get_total_pages', return_value=2), \
         patch('ao3downloader.parse_soup.get_work_and_series_urls', side_effect=[[work1], [work2]]), \
         patch('ao3downloader.parse_text.get_page_number', side_effect=[1, 2, 2]), \
         patch('ao3downloader.parse_text.get_next_page', return_value=page2), \
         patch.object(Ao3, 'download_work') as mock_dl:
        ao3.download_recursive(LISTING_URL, {}, [])

    assert mock_dl.call_count == 2
    assert repo.get_soup.call_count == 2


def test_download_recursive_listing_respects_page_limit() -> None:
    ao3, repo, _ = make_ao3(pages=2)
    work1 = 'https://archiveofourown.org/works/111'
    work2 = 'https://archiveofourown.org/works/222'
    page2 = LISTING_URL + '?page=2'
    page3 = LISTING_URL + '?page=3'

    with patch('ao3downloader.parse_text.is_work', side_effect=lambda url: '/works/' in url), \
         patch('ao3downloader.parse_text.is_series', return_value=False), \
         patch('ao3downloader.parse_soup.get_total_pages', return_value=5), \
         patch('ao3downloader.parse_soup.get_work_and_series_urls', side_effect=[[work1], [work2]]), \
         patch('ao3downloader.parse_text.get_page_number', side_effect=[1, 2, 2, 3]), \
         patch('ao3downloader.parse_text.get_next_page', side_effect=[page2, page3]), \
         patch.object(Ao3, 'download_work') as mock_dl:
        ao3.download_recursive(LISTING_URL, {}, [])

    assert mock_dl.call_count == 2
    assert repo.get_soup.call_count == 2


def test_download_recursive_mark_mode_refetches_same_url() -> None:
    """In mark mode, the same URL is re-fetched each iteration (no page increment).
    Breaks when total_pages drops to <= 1 (works disappear after being marked read)."""
    ao3, repo, _ = make_ao3(mark=True)
    work1 = 'https://archiveofourown.org/works/111'
    work2 = 'https://archiveofourown.org/works/222'
    soup1 = MagicMock()
    soup2 = MagicMock()
    repo.get_soup.side_effect = [soup1, soup2]

    with patch('ao3downloader.parse_text.is_work', side_effect=lambda url: '/works/' in url), \
         patch('ao3downloader.parse_text.is_series', return_value=False), \
         patch('ao3downloader.parse_soup.get_total_pages', side_effect=lambda s: 2 if s is soup1 else 1), \
         patch('ao3downloader.parse_soup.get_work_and_series_urls', side_effect=[[work1], [work2]]), \
         patch('ao3downloader.parse_text.get_next_page') as mock_next, \
         patch.object(Ao3, 'download_work') as mock_dl:
        ao3.download_recursive(LISTING_URL, {}, [])

    mock_next.assert_not_called()
    assert mock_dl.call_count == 2
    assert repo.get_soup.call_count == 2


def test_download_recursive_listing_passes_listing_soup_to_works() -> None:
    ao3, repo, _ = make_ao3()
    work1 = 'https://archiveofourown.org/works/111'
    listing_soup = MagicMock()
    repo.get_soup.return_value = listing_soup

    with patch('ao3downloader.parse_text.is_work', side_effect=lambda url: '/works/' in url), \
         patch('ao3downloader.parse_text.is_series', return_value=False), \
         patch('ao3downloader.parse_soup.get_total_pages', return_value=None), \
         patch('ao3downloader.parse_soup.get_work_and_series_urls', return_value=[work1]), \
         patch('ao3downloader.parse_text.get_page_number', return_value=1), \
         patch.object(Ao3, Ao3.download_work.__name__) as mock_dl:
        ao3.download_recursive(LISTING_URL, {}, [])

    mock_dl.assert_called_once_with(work1, {}, listing_soup)


def test_download_recursive_mark_mode_breaks_on_none() -> None:
    """Mark mode also breaks when total_pages is None."""
    ao3, repo, _ = make_ao3(mark=True)
    work1 = 'https://archiveofourown.org/works/111'

    with patch('ao3downloader.parse_text.is_work', side_effect=lambda url: '/works/' in url), \
         patch('ao3downloader.parse_text.is_series', return_value=False), \
         patch('ao3downloader.parse_soup.get_total_pages', return_value=None), \
         patch('ao3downloader.parse_soup.get_work_and_series_urls', return_value=[work1]), \
         patch.object(Ao3, 'download_work'):
        ao3.download_recursive(LISTING_URL, {}, [])

    assert repo.get_soup.call_count == 1

# endregion

# region download_series()

def test_download_series_single_page() -> None:
    ao3, _, _ = make_ao3()
    work1 = 'https://archiveofourown.org/works/111'
    work2 = 'https://archiveofourown.org/works/222'

    with patch.object(Ao3, 'proceed', side_effect=lambda soup: soup), \
         patch('ao3downloader.parse_soup.get_total_pages', return_value=None), \
         patch('ao3downloader.parse_soup.get_work_urls', return_value=[work1, work2]), \
         patch('ao3downloader.parse_text.get_page_number', return_value=1), \
         patch.object(Ao3, 'download_recursive') as mock_dr:
        ao3.download_series(SERIES_URL, {}, [])

    assert mock_dr.call_count == 2


def test_download_series_multi_page() -> None:
    ao3, repo, _ = make_ao3()
    work1 = 'https://archiveofourown.org/works/111'
    work2 = 'https://archiveofourown.org/works/222'
    page2 = SERIES_URL + '?page=2'

    with patch.object(Ao3, 'proceed', side_effect=lambda soup: soup), \
         patch('ao3downloader.parse_soup.get_total_pages', return_value=2), \
         patch('ao3downloader.parse_soup.get_work_urls', side_effect=[[work1], [work2]]), \
         patch('ao3downloader.parse_text.get_page_number', side_effect=[1, 2]), \
         patch('ao3downloader.parse_text.get_next_page', return_value=page2), \
         patch.object(Ao3, 'download_recursive') as mock_dr:
        ao3.download_series(SERIES_URL, {}, [])

    assert mock_dr.call_count == 2
    assert repo.get_soup.call_count == 2


def test_download_series_calls_proceed() -> None:
    ao3, _, _ = make_ao3()

    with patch.object(Ao3, 'proceed', side_effect=lambda soup: soup) as mock_proceed, \
         patch('ao3downloader.parse_soup.get_total_pages', return_value=None), \
         patch('ao3downloader.parse_soup.get_work_urls', return_value=[]), \
         patch('ao3downloader.parse_text.get_page_number', return_value=1):
        ao3.download_series(SERIES_URL, {}, [])

    mock_proceed.assert_called_once()


def test_download_series_passes_series_soup_to_works() -> None:
    ao3, repo, _ = make_ao3()
    work1 = 'https://archiveofourown.org/works/111'
    series_soup = MagicMock()
    repo.get_soup.return_value = series_soup

    with patch.object(Ao3, Ao3.proceed.__name__, side_effect=lambda soup: soup), \
         patch('ao3downloader.parse_soup.get_total_pages', return_value=None), \
         patch('ao3downloader.parse_soup.get_work_urls', return_value=[work1]), \
         patch('ao3downloader.parse_text.get_page_number', return_value=1), \
         patch.object(Ao3, Ao3.download_recursive.__name__) as mock_dr:
        ao3.download_series(SERIES_URL, {}, [])

    mock_dr.assert_called_once_with(work1, {}, [], series_soup)


def test_download_series_exception_logs_with_series_link() -> None:
    ao3, repo, _ = make_ao3()
    repo.get_soup.side_effect = Exception('network error')

    log: dict[str, object] = {}
    ao3.download_series(SERIES_URL, log, [])

    assert log['link'] == SERIES_URL
    assert log['success'] is False
    assert log['error'] == 'network error'

# endregion

# region Entry points — download(), update(), update_series()

def test_download_creates_visited_list() -> None:
    ao3, _, _ = make_ao3()
    with patch.object(Ao3, 'download_recursive') as mock_dr:
        ao3.download(WORK_URL)

    assert mock_dr.call_args is not None
    args = mock_dr.call_args[0]
    assert isinstance(args[2], list)


def test_download_uses_callers_visited_list_even_when_empty() -> None:
    """Works visited by one call have to be visible to the caller's next call."""
    ao3, _, _ = make_ao3()
    visited: list[str] = []
    with patch.object(Ao3, Ao3.download_work.__name__):
        ao3.download(WORK_URL, visited)

    assert visited == [WORK_URL]


def test_download_catches_exception() -> None:
    ao3, _, fileops = make_ao3()
    with patch.object(Ao3, 'download_recursive', side_effect=Exception('boom')):
        ao3.download(WORK_URL)

    fileops.write_log.assert_called_once()
    assert fileops.write_log.call_args is not None
    log = fileops.write_log.call_args[0][0]
    assert log['success'] is False


def test_update_passes_chapters_and_looked_up_listing() -> None:
    ao3, repo, _ = make_ao3(id_search=True)
    repo.get_soup.return_value = get_search_soup()
    listings = ao3.work_listings([WORK_URL], required=True)
    with patch.object(Ao3, Ao3.update_work.__name__) as mock_uw:
        ao3.update(WORK_URL, 5, listings)

    mock_uw.assert_called_once_with(WORK_URL, {}, 5, repo.get_soup.return_value)


def test_update_catches_exception() -> None:
    ao3, _, fileops = make_ao3()
    with patch.object(Ao3, Ao3.update_work.__name__, side_effect=Exception('boom')):
        ao3.update(WORK_URL, 5)

    fileops.write_log.assert_called_once()
    assert fileops.write_log.call_args is not None
    log = fileops.write_log.call_args[0][0]
    assert log['success'] is False


def test_update_series_delegates() -> None:
    ao3, _, _ = make_ao3()
    visited = ['already']
    with patch.object(Ao3, 'download_series') as mock_ds:
        ao3.update_series(SERIES_URL, visited)

    assert mock_ds.call_args is not None
    args = mock_ds.call_args[0]
    assert args[0] == SERIES_URL


def test_update_series_catches_exception() -> None:
    ao3, _, fileops = make_ao3()
    with patch.object(Ao3, 'download_series', side_effect=Exception('boom')):
        ao3.update_series(SERIES_URL, [])

    fileops.write_log.assert_called_once()
    assert fileops.write_log.call_args is not None
    log = fileops.write_log.call_args[0][0]
    assert log['success'] is False

# endregion

# region get_work_links_recursive()

def test_get_work_links_returns_collected_links() -> None:
    ao3, _, _ = make_ao3()
    with patch.object(Ao3, 'get_work_links_recursive') as mock_rec:
        def populate_links(links_list: dict[str, dict | None], *args: object) -> None:
            links_list[WORK_URL] = None
        mock_rec.side_effect = populate_links
        result = ao3.get_work_links(LISTING_URL, False)

    assert result == {WORK_URL: None}


def test_get_work_links_catches_exception() -> None:
    ao3, _, fileops = make_ao3()
    with patch.object(Ao3, 'get_work_links_recursive', side_effect=Exception('boom')):
        result = ao3.get_work_links(LISTING_URL, False)

    assert result == {}  # returns empty dict on error
    fileops.write_log.assert_called_once()
    assert fileops.write_log.call_args is not None
    log = fileops.write_log.call_args[0][0]
    assert log['success'] is False
    assert log['message'] == strings.ERROR_LINKS_LIST


def test_get_work_links_recursive_listing_paginates() -> None:
    ao3, repo, _ = make_ao3()
    work1 = 'https://archiveofourown.org/works/111'
    work2 = 'https://archiveofourown.org/works/222'
    page2 = LISTING_URL + '?page=2'
    links_list: dict[str, dict | None] = {}

    with patch('ao3downloader.parse_text.is_work', side_effect=lambda url: '/works/' in url), \
         patch('ao3downloader.parse_text.is_series', return_value=False), \
         patch('ao3downloader.parse_soup.get_total_pages', return_value=2), \
         patch('ao3downloader.parse_soup.get_work_and_series_urls', side_effect=[[work1], [work2]]), \
         patch('ao3downloader.parse_text.get_page_number', side_effect=[1, 2, 2]), \
         patch('ao3downloader.parse_text.get_next_page', return_value=page2):
        ao3.get_work_links_recursive(links_list, LISTING_URL, [], False)

    assert work1 in links_list
    assert work2 in links_list
    assert repo.get_soup.call_count == 2


def test_get_work_links_work_with_metadata() -> None:
    ao3, _, _ = make_ao3()
    links_list: dict[str, dict | None] = {}
    soup = MagicMock()
    metadata_dict = {'title': 'My Work', 'author': 'Author'}

    with patch('ao3downloader.parse_text.is_work', return_value=True), \
         patch('ao3downloader.parse_soup.get_work_metadata_from_list', return_value=metadata_dict):
        ao3.get_work_links_recursive(links_list, WORK_URL, [], True, soup)

    assert links_list[WORK_URL] == metadata_dict


def test_get_work_links_work_without_metadata() -> None:
    ao3, _, _ = make_ao3()
    links_list: dict[str, dict | None] = {}

    with patch('ao3downloader.parse_text.is_work', return_value=True):
        ao3.get_work_links_recursive(links_list, WORK_URL, [], False)

    assert WORK_URL in links_list
    assert links_list[WORK_URL] is None


def test_get_work_links_duplicate_work_skipped() -> None:
    ao3, _, _ = make_ao3()
    links_list: dict[str, dict | None] = {WORK_URL: None}

    with patch('ao3downloader.parse_text.is_work', return_value=True), \
         patch('ao3downloader.parse_soup.get_work_metadata_from_list') as mock_meta:
        ao3.get_work_links_recursive(links_list, WORK_URL, [], True)

    mock_meta.assert_not_called()


def test_get_work_links_series_collects_works() -> None:
    ao3, _, _ = make_ao3()
    links_list: dict[str, dict | None] = {}
    work1 = 'https://archiveofourown.org/works/111'
    work2 = 'https://archiveofourown.org/works/222'

    with patch('ao3downloader.parse_text.is_work', side_effect=lambda url: '/works/' in url), \
         patch('ao3downloader.parse_text.is_series', side_effect=lambda url: '/series/' in url), \
         patch.object(Ao3, 'proceed', side_effect=lambda soup: soup), \
         patch('ao3downloader.parse_soup.get_total_pages', return_value=None), \
         patch('ao3downloader.parse_soup.get_work_urls', return_value=[work1, work2]), \
         patch('ao3downloader.parse_text.get_page_number', return_value=1):
        ao3.get_work_links_recursive(links_list, SERIES_URL, [], False)

    assert work1 in links_list
    assert work2 in links_list


def test_get_work_links_duplicate_series_skipped() -> None:
    ao3, repo, _ = make_ao3()
    visited_series = [SERIES_URL]

    with patch('ao3downloader.parse_text.is_work', return_value=False), \
         patch('ao3downloader.parse_text.is_series', return_value=True):
        ao3.get_work_links_recursive({}, SERIES_URL, visited_series, False)

    repo.get_soup.assert_not_called()


def test_get_work_links_invalid_link() -> None:
    ao3, _, _ = make_ao3()
    with patch('ao3downloader.parse_text.is_work', return_value=False), \
         patch('ao3downloader.parse_text.is_series', return_value=False):
        with pytest.raises(exceptions.InvalidLinkException):
            ao3.get_work_links_recursive({}, 'https://example.com/fic', [], False)

# endregion

# region looking up listings by work id

def work_link(worknum: int) -> str:
    return f'https://archiveofourown.org/works/{worknum}'


def get_search_soup(results_html: str = '') -> BeautifulSoup:
    """A work search results page containing the given results."""
    return BeautifulSoup(f'<div id="main" class="works-search region">{results_html}</div>', 'html.parser')


def get_searched_worknums(repo: MagicMock) -> list[list[int]]:
    """The work numbers requested by each id search made through the repo, in order."""
    searches = []
    for call in repo.get_soup.call_args_list:
        query = parse_qs(urlparse(call.args[0]).query).get(strings.AO3_ID_SEARCH_PARAM)
        if query: searches.append([int(x) for x in re.findall(r'\d+', query[0])])
    return searches


def test_work_listings_batches_requests_in_link_order() -> None:
    ao3, repo, _ = make_ao3(id_search=True)
    size = strings.AO3_WORKS_PER_PAGE
    worknums = list(range(1, size * 2 + 6))
    soups = [get_search_soup(f'<p>{x}</p>') for x in range(3)]  # distinct content, so they don't compare equal
    repo.get_soup.side_effect = soups

    listings = ao3.work_listings([work_link(x) for x in worknums])
    repo.get_soup.assert_not_called()  # nothing is requested until a work is asked for
    results = [listings.get(work_link(x)) for x in worknums]

    assert get_searched_worknums(repo) == [worknums[:size], worknums[size:size * 2], worknums[size * 2:]]
    assert results == [soups[0]] * size + [soups[1]] * size + [soups[2]] * 5


def test_work_listings_only_looks_up_wanted_work_links() -> None:
    ao3, repo, _ = make_ao3(id_search=True)
    repo.get_soup.return_value = get_search_soup()
    # a work number from another site would find an unrelated ao3 work
    other_site = 'https://example.com/works/55'
    links = [work_link(1), SERIES_URL, work_link(2), LISTING_URL, other_site, work_link(1), work_link(3)]

    listings = ao3.work_listings(links, [work_link(2)])
    results = {link: listings.get(link) for link in links}

    assert get_searched_worknums(repo) == [[1, 3]]
    assert results[work_link(1)] is results[work_link(3)] is repo.get_soup.return_value
    assert results[work_link(2)] is results[SERIES_URL] is results[LISTING_URL] is results[other_site] is None


def test_work_listings_unknown_work_is_not_looked_up() -> None:
    ao3, repo, _ = make_ao3(id_search=True)
    listings = ao3.work_listings([work_link(1)])

    assert listings.get(work_link(99)) is None
    repo.get_soup.assert_not_called()


def test_work_listings_turned_off_makes_no_requests() -> None:
    ao3, repo, _ = make_ao3(id_search=False)
    listings = ao3.work_listings([work_link(1)])

    assert listings.get(work_link(1)) is None
    repo.get_soup.assert_not_called()


def test_work_listings_failed_search_only_affects_its_own_batch(capsys: pytest.CaptureFixture[str]) -> None:
    """A search that fails because ao3 is struggling says nothing about whether the next one will."""
    ao3, repo, fileops = make_ao3(id_search=True)
    size = strings.AO3_WORKS_PER_PAGE
    soup = get_search_soup()
    repo.get_soup.side_effect = [exceptions.OutOfTimeException('too slow'), soup]
    worknums = list(range(1, size * 2 + 1))

    listings = ao3.work_listings([work_link(x) for x in worknums])
    results = [listings.get(work_link(x)) for x in worknums]

    assert results == [None] * size + [soup] * size
    fileops.write_log.assert_called_once()
    log = fileops.write_log.call_args[0][0]
    assert log['message'] == strings.INFO_ID_SEARCH_SKIPPED.format(size)
    assert log['error'] == 'too slow'
    # only downloads are marked as successful or not - other parts of the script use that to pick out works
    assert 'success' not in log
    # running out of time is an expected outcome, not something that needs a stacktrace to explain
    assert 'stacktrace' not in log
    assert log['message'] in capsys.readouterr().out


def test_work_listings_failed_searches_are_only_announced_once(capsys: pytest.CaptureFixture[str]) -> None:
    """While ao3 is struggling every batch can fail, and repeating the message each time helps nobody."""
    ao3, repo, fileops = make_ao3(id_search=True)
    size = strings.AO3_WORKS_PER_PAGE
    repo.get_soup.side_effect = exceptions.OutOfTimeException('too slow')
    worknums = list(range(1, size * 3 + 1))

    listings = ao3.work_listings([work_link(x) for x in worknums])
    for worknum in worknums: listings.get(work_link(worknum))

    message = strings.INFO_ID_SEARCH_SKIPPED.format(size)
    out = capsys.readouterr().out
    assert out.count(message) == 1
    # every failure still goes in the log
    assert [call.args[0]['message'] for call in fileops.write_log.call_args_list] == [message] * 3


def test_work_listings_unexpected_search_error_is_logged_with_stacktrace() -> None:
    ao3, repo, fileops = make_ao3(id_search=True)
    repo.get_soup.side_effect = ValueError('boom')

    ao3.work_listings([work_link(1), work_link(2)]).get(work_link(1))

    log = fileops.write_log.call_args[0][0]
    assert log['error'] == 'boom'
    assert ValueError.__name__ in log['stacktrace']


@pytest.mark.parametrize('count', [2, strings.AO3_WORKS_PER_PAGE])
def test_work_listings_search_is_allowed_more_time_for_more_works(count: int) -> None:
    """The search replaces one work page request per work, so that is what it is worth waiting for."""
    ao3, repo, _ = make_ao3(id_search=True)
    repo.get_soup.return_value = get_search_soup()
    worknums = list(range(1, count + 1))

    ao3.work_listings([work_link(x) for x in worknums]).get(work_link(1))

    repo.get_soup.assert_called_once_with(
        parse_text.get_id_search_url([str(x) for x in worknums]), count * strings.AO3_ESTIMATED_SECONDS_PER_WORK)


def test_work_listings_single_work_is_not_looked_up() -> None:
    """Searching for one work costs a request, which is all that getting its work page would cost."""
    ao3, repo, _ = make_ao3(id_search=True)
    size = strings.AO3_WORKS_PER_PAGE
    repo.get_soup.return_value = get_search_soup()
    worknums = list(range(1, size + 2))  # one full batch, and one work left over

    listings = ao3.work_listings([work_link(x) for x in worknums])
    results = [listings.get(work_link(x)) for x in worknums]

    assert get_searched_worknums(repo) == [worknums[:size]]
    assert results == [repo.get_soup.return_value] * size + [None]


def test_work_listings_required_lookup_is_not_limited() -> None:
    """With no other source for the blurb, even one work is looked up, with the normal retry rules."""
    ao3, repo, _ = make_ao3(id_search=True)
    repo.get_soup.return_value = get_search_soup()

    result = ao3.work_listings([work_link(1)], required=True).get(work_link(1))

    assert result is repo.get_soup.return_value
    repo.get_soup.assert_called_once_with(parse_text.get_id_search_url(['1']), None)


@pytest.mark.parametrize('page_html', [
    '<div id="main" class="sessions-new region"></div>',
    '<div class="flash error">syntax error</div><div id="main" class="works-search region"></div>',
], ids=['some other page', 'search that ao3 could not run'])
def test_work_listings_stops_searching_after_a_response_without_results(page_html: str) -> None:
    """A response that isn't search results is treated the same way as a failed request."""
    ao3, repo, fileops = make_ao3(id_search=True)
    repo.get_soup.return_value = BeautifulSoup(page_html, 'html.parser')
    worknums = list(range(1, strings.AO3_WORKS_PER_PAGE * 2 + 1))

    listings = ao3.work_listings([work_link(x) for x in worknums])
    results = [listings.get(work_link(x)) for x in worknums]

    assert results == [None] * len(worknums)
    assert repo.get_soup.call_count == 1
    fileops.write_log.assert_called_once()
    assert fileops.write_log.call_args[0][0]['error'] == strings.ERROR_ID_SEARCH_PAGE


@pytest.mark.parametrize('ao3_kwargs', [
    {'workskins': True},
    {'images': True},
    {'mark': True},
], ids=['workskins enabled', 'images enabled', 'mark enabled'])
def test_download_looks_nothing_up_when_work_page_is_required(ao3_kwargs: dict) -> None:
    ao3, repo, _ = make_ao3(id_search=True, **ao3_kwargs)
    repo.get_soup.return_value = get_search_soup()
    links = [work_link(1), work_link(2)]
    listings = ao3.work_listings(links)

    with patch.object(Ao3, Ao3.download_work.__name__) as mock_dl:
        ao3.download(links[0], listings=listings)

    repo.get_soup.assert_not_called()
    mock_dl.assert_called_once_with(links[0], {}, None)
    # the blurbs are still useful for other things
    assert listings.get(links[0]) is repo.get_soup.return_value


def test_download_looks_works_up_when_blurbs_can_be_downloaded_from() -> None:
    ao3, repo, _ = make_ao3(id_search=True)
    repo.get_soup.return_value = get_search_soup()
    links = [work_link(1), work_link(2)]

    with patch.object(Ao3, Ao3.download_work.__name__) as mock_dl:
        ao3.download(links[0], listings=ao3.work_listings(links))

    mock_dl.assert_called_once_with(links[0], {}, repo.get_soup.return_value)


def test_download_does_not_look_up_visited_works() -> None:
    """A work that was visited after the listings were prepared is about to be skipped,
    so there is nothing to gain from looking it up."""
    ao3, repo, _ = make_ao3(id_search=True)
    links = [work_link(1), work_link(2)]
    listings = ao3.work_listings(links)

    with patch.object(Ao3, Ao3.download_work.__name__) as mock_dl:
        ao3.download(links[0], [links[0]], listings)

    repo.get_soup.assert_not_called()
    mock_dl.assert_not_called()

# endregion

# region pages that link to works without blurbs

SUBSCRIPTIONS_URL = 'https://archiveofourown.org/users/test/subscriptions'
OTHER_WORK_URL = 'https://archiveofourown.org/works/456'

# like the subscriptions page, this links to works but has none of the blurb data
BLURBLESS_PAGE_HTML = '''
<dl class="subscription index group">
  <dt><a href="/works/123">My Work</a> by <a rel="author" href="/users/someone">someone</a></dt>
  <dt><a href="/works/456">Other Work</a> by <a rel="author" href="/users/someone">someone</a></dt>
</dl>
'''


def serve_pages(repo: MagicMock, page_html: str, search_html: str = BLURB_LISTING_HTML) -> None:
    """Make the repo return one page for id searches and another for everything else."""
    page_soup = get_blurb_listing_soup(page_html)
    search_soup = get_search_soup(search_html)
    repo.get_soup.side_effect = (
        lambda url, *args, **kwargs: search_soup if strings.AO3_ID_SEARCH_URL.format('') in url else page_soup)


def test_download_recursive_blurbless_page_downloads_from_looked_up_blurbs() -> None:
    ao3, repo, fileops = make_ao3(filetypes=['EPUB'], id_search=True)
    serve_pages(repo, BLURBLESS_PAGE_HTML)
    repo.get_book_response.return_value = make_download_response()

    with patch.object(Ao3, Ao3.get_work_soup.__name__, side_effect=exceptions.DeletedException('Deleted')) as mock_work_page:
        ao3.download_recursive(SUBSCRIPTIONS_URL, {}, [])

    # one request for the page and one search for both of its works
    assert repo.get_soup.call_count == 2
    assert get_searched_worknums(repo) == [[123, 456]]
    # the work that the search found is downloaded without visiting its page
    repo.get_book_response.assert_called_once_with(CONSTRUCTED_EPUB_URL)
    fileops.save_bytes.assert_called_once_with('123 My Work - someone.epub', b'book')
    # the work that the search did not find is handled by the work page as usual
    mock_work_page.assert_called_once_with(OTHER_WORK_URL)


def test_download_recursive_blurbless_page_skips_visited_works() -> None:
    ao3, repo, _ = make_ao3(id_search=True)
    third_work = '<dt><a href="/works/789">Third Work</a></dt></dl>'
    serve_pages(repo, BLURBLESS_PAGE_HTML.replace('</dl>', third_work))

    with patch.object(Ao3, Ao3.download_work.__name__):
        ao3.download_recursive(SUBSCRIPTIONS_URL, {}, [OTHER_WORK_URL])

    assert get_searched_worknums(repo) == [[123, 789]]


def test_download_recursive_page_with_blurbs_is_not_looked_up() -> None:
    ao3, repo, _ = make_ao3(id_search=True)
    serve_pages(repo, BLURB_LISTING_HTML)

    with patch.object(Ao3, Ao3.download_work.__name__) as mock_dl:
        ao3.download_recursive(LISTING_URL, {}, [])

    assert get_searched_worknums(repo) == []
    mock_dl.assert_called_once()


def test_download_recursive_blurbless_page_not_looked_up_when_work_page_is_required() -> None:
    ao3, repo, _ = make_ao3(id_search=True, images=True)
    serve_pages(repo, BLURBLESS_PAGE_HTML)

    with patch.object(Ao3, Ao3.download_work.__name__) as mock_dl:
        ao3.download_recursive(SUBSCRIPTIONS_URL, {}, [])

    assert get_searched_worknums(repo) == []
    assert mock_dl.call_count == 2


def test_get_work_links_blurbless_page_gets_metadata_from_looked_up_blurbs() -> None:
    ao3, repo, _ = make_ao3(id_search=True)
    serve_pages(repo, BLURBLESS_PAGE_HTML)

    result = ao3.get_work_links(SUBSCRIPTIONS_URL, True)

    assert get_searched_worknums(repo) == [[123, 456]]
    assert result[WORK_URL]['title'] == 'My Work'
    assert 'error' not in result[WORK_URL]
    # a work that the search did not find is reported the same way as before
    assert result[OTHER_WORK_URL] == {'error': strings.ERROR_WORK_BLURB}


def test_get_work_links_blurbless_page_not_looked_up_without_metadata() -> None:
    ao3, repo, _ = make_ao3(id_search=True)
    serve_pages(repo, BLURBLESS_PAGE_HTML)

    result = ao3.get_work_links(SUBSCRIPTIONS_URL, False)

    assert get_searched_worknums(repo) == []
    assert result == {WORK_URL: None, OTHER_WORK_URL: None}

# endregion

# region listing pages that can't be loaded

def listing_page_link(page: int) -> str:
    return LISTING_URL if page == 1 else f'{LISTING_URL}?page={page}'


def get_listing_page_soup(page: int, total_pages: int) -> BeautifulSoup:
    """A page of a listing which has one work on each page, numbered the same as its page."""
    pagination = ''.join(f'<li>{x}</li>' for x in range(1, total_pages + 1))
    return BeautifulSoup(
        f'<ol class="pagination">{pagination}</ol>'
        f'<ol class="work index group"><li><a href="/works/{page}">work</a></li></ol>', 'html.parser')


def serve_listing(repo: MagicMock, total_pages: int, failing: Collection[int] = ()) -> None:
    """Make the repo serve a listing with one work per page, where the given pages time out."""
    def get_soup(link: str, **kwargs: object) -> BeautifulSoup:
        page = parse_text.get_page_number(link)
        if page in failing: raise exceptions.TimeoutException(f'page {page} timed out')
        return get_listing_page_soup(page, total_pages)
    repo.get_soup.side_effect = get_soup


def download_listing(ao3: Ao3) -> list[str]:
    """Download the listing being served, and return the works it tried to download."""
    with patch.object(Ao3, Ao3.download_work.__name__) as mock_dl:
        ao3.download(LISTING_URL)
    return [call.args[0] for call in mock_dl.call_args_list]


def get_listing_links(ao3: Ao3) -> list[str]:
    """Get the work links from the listing being served."""
    return list(ao3.get_work_links(LISTING_URL, False))


# both ways of going through the works on a listing. each returns the works that it found
visit_listing_with = pytest.mark.parametrize('visit_listing', [download_listing, get_listing_links])
VisitListing = Callable[[Ao3], list[str]]


def get_failure_logs(fileops: MagicMock) -> list[dict]:
    logs = [call.args[0] for call in fileops.write_log.call_args_list]
    return [x for x in logs if x.get('success') is False]


def get_resume_link(fileops: MagicMock) -> str:
    """The page that the user would be offered to resume from on their next download."""
    logs = [call.args[0] for call in fileops.write_log.call_args_list]
    return [x['link'] for x in logs if x.get('message') == strings.INFO_STARTING_PAGE][-1]


@visit_listing_with
def test_listing_skips_page_that_fails_to_load(visit_listing: VisitListing, capsys: pytest.CaptureFixture[str]) -> None:
    ao3, repo, fileops = make_ao3()
    serve_listing(repo, total_pages=3, failing=[2])

    works = visit_listing(ao3)

    assert works == [work_link(1), work_link(3)]
    failure, = get_failure_logs(fileops)
    assert failure['link'] == listing_page_link(2)
    assert failure['message'] == strings.ERROR_LISTING_PAGE
    assert failure['error'] == 'page 2 timed out'
    assert listing_page_link(2) in capsys.readouterr().out


@visit_listing_with
def test_listing_ends_when_pages_in_a_row_fail_to_load(visit_listing: VisitListing, capsys: pytest.CaptureFixture[str]) -> None:
    ao3, repo, fileops = make_ao3()
    failing = [2 + x for x in range(strings.AO3_LISTING_MAX_FAILED_PAGES)]
    serve_listing(repo, total_pages=failing[-1] + 5, failing=failing)

    works = visit_listing(ao3)

    assert works == [work_link(1)]
    assert repo.get_soup.call_count == failing[-1] # nothing after the last failed page was requested
    failures = get_failure_logs(fileops)
    assert [x['link'] for x in failures] == [listing_page_link(x) for x in failing]
    assert failures[-1]['message'] == strings.ERROR_LISTING_PAGE_STOPPED
    assert all(x['message'] == strings.ERROR_LISTING_PAGE for x in failures[:-1])
    # resuming has to start from the first page that was missed, not the last one that was tried
    assert get_resume_link(fileops) == listing_page_link(failing[0])
    assert strings.INFO_PAGES_FAILED_STOP in capsys.readouterr().out


@visit_listing_with
def test_listing_only_ends_for_failed_pages_that_are_in_a_row(visit_listing: VisitListing) -> None:
    ao3, repo, fileops = make_ao3()
    serve_listing(repo, total_pages=7, failing=[2, 4, 6])

    works = visit_listing(ao3)

    assert works == [work_link(x) for x in [1, 3, 5, 7]]
    assert get_resume_link(fileops) == listing_page_link(7)


@visit_listing_with
def test_listing_ends_when_first_page_fails_to_load(visit_listing: VisitListing) -> None:
    """Without the first page there is no page count, so no way of knowing if there are more pages."""
    ao3, repo, fileops = make_ao3()
    serve_listing(repo, total_pages=3, failing=[1])

    works = visit_listing(ao3)

    assert works == []
    assert repo.get_soup.call_count == 1
    failure, = get_failure_logs(fileops)
    assert failure['link'] == LISTING_URL
    assert failure['message'] == strings.ERROR_LISTING_PAGE_STOPPED


def test_download_mark_mode_stops_when_page_fails_to_load() -> None:
    """Mark mode requests the same page until it is empty, so skipping it would just request it again."""
    ao3, repo, fileops = make_ao3(mark=True)
    page = get_listing_page_soup(1, total_pages=3)
    repo.get_soup.side_effect = [page, exceptions.TimeoutException('boom'), page, page]

    download_listing(ao3)

    assert repo.get_soup.call_count == 2
    failure, = get_failure_logs(fileops)
    assert failure['message'] == strings.ERROR_LISTING_PAGE_STOPPED


def test_download_unexpected_error_on_listing_page_is_logged_with_page_link() -> None:
    ao3, repo, fileops = make_ao3()
    serve_listing(repo, total_pages=3)

    with patch.object(parse_soup, parse_soup.get_work_and_series_urls.__name__, side_effect=[[], Exception('boom')]):
        download_listing(ao3)

    failure, = get_failure_logs(fileops)
    assert failure['link'] == listing_page_link(2)


@visit_listing_with
def test_listing_pages_are_allowed_extra_time_for_timeouts(visit_listing: VisitListing) -> None:
    ao3, repo, _ = make_ao3()
    serve_listing(repo, total_pages=1)

    visit_listing(ao3)

    repo.get_soup.assert_called_once_with(LISTING_URL, min_timeout_seconds=strings.AO3_LISTING_MIN_TIMEOUT_SECONDS)

# endregion

# region Constructor

def test_init_reads_booleans_from_ini() -> None:
    ao3, _, fileops = make_ao3(debug=True, workskins=True)
    assert ao3.debug is True
    assert ao3.workskins is True
    fileops.get_ini_value_boolean.assert_any_call(strings.INI_DEBUG_LOGGING, False)
    fileops.get_ini_value_boolean.assert_any_call(strings.INI_LOG_WORKSKINS, False)

# endregion
