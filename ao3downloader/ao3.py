"""Download works from ao3."""

import itertools
import logging
import os
import traceback
from typing import Callable, Collection, Iterable, Iterator

import requests
from bs4 import BeautifulSoup

from ao3downloader import console, exceptions, parse_soup, parse_text, strings
from ao3downloader.fileio import FileOps
from ao3downloader.repo import Repository


class WorkListings:
    """Generates synthetic work listing pages based on work ids, for more efficient metadata lookups.

    Works are looked up lazily and in batches: no requests are made until a listing is asked
    for, and that request also covers the works that come next in the list of links. Only the 
    most recent batch is kept, so listings should be asked for in the same order as the links 
    were given. A work requested after a later batch has replaced its batch gets no listing."""

    def __init__(
            self,
            fetch: Callable[[list[str]], BeautifulSoup | None],
            links: Iterable[str],
            skip: Collection[str] = ()) -> None:
        skipped = set(skip)
        worknums = [self.get_work_number(x) for x in links if x not in skipped]
        self.fetch = fetch
        self.pending = dict.fromkeys(x for x in worknums if x)
        self.batch: list[str] = []
        self.listing: BeautifulSoup | None = None


    def get(self, link: str) -> BeautifulSoup | None:
        """Get the listing page that this work was looked up on, or None if there isn't one.
        If the work has not been looked up yet, this requests the batch of works starting with it."""

        worknum = self.get_work_number(link)
        if not worknum: return None

        if worknum in self.pending:
            del self.pending[worknum]
            others = list(itertools.islice(self.pending, strings.AO3_WORKS_PER_PAGE - 1))
            for other in others: del self.pending[other]
            self.batch = [worknum] + others
            self.listing = self.fetch(self.batch)

        return self.listing if worknum in self.batch else None


    @staticmethod
    def get_work_number(link: str) -> str | None:
        """Get the work number from a link, ignoring links to other sites."""

        if strings.AO3_DOMAIN not in link.lower(): return None
        return parse_text.get_work_number(link)


class Ao3:
    def __init__(
            self, 
            repo: Repository, 
            fileops: FileOps, 
            filetypes: list[str], 
            pages: int | None, 
            series: bool, 
            images: bool, 
            mark: bool = False) -> None:
        self.repo = repo
        self.fileops = fileops
        self.filetypes = filetypes
        self.pages = pages
        self.series = series
        self.images = images
        self.mark = mark
        self.debug = fileops.get_ini_value_boolean(strings.INI_DEBUG_LOGGING, False)
        self.workskins = fileops.get_ini_value_boolean(strings.INI_LOG_WORKSKINS, False)
        self.id_search = fileops.get_ini_value_boolean(strings.INI_USE_ID_SEARCH, True)
        self.id_search_skipped = False
        self.pattern = fileops.get_ini_value(strings.INI_NAME_PATTERN, strings.INI_DEFAULT_NAME_PATTERN)
        self.maximum = fileops.get_ini_value_integer(strings.INI_NAME_LENGTH, strings.INI_DEFAULT_NAME_LENGTH)
        self.blurb_downloads = self.can_download_from_blurb()


    def download(self, link: str, visited: list[str] | None = None, listings: WorkListings | None = None) -> None:

        log = {}
        if visited is None: visited = []

        try:
            listing_soup = self.get_download_listing(listings, link, visited)
            self.download_recursive(link, log, visited, listing_soup)
        except Exception as e:
            self.log_error(log, e)


    def update(self, link: str, chapters: int, listings: WorkListings | None = None) -> None:

        log = {}

        try:
            listing_soup = None if listings is None else listings.get(link)
            self.update_work(link, log, chapters, listing_soup)
        except Exception as e:
            self.log_error(log, e)


    def update_series(self, link: str, visited: list[str]) -> None:

        log = {}

        try:
            self.download_series(link, log, visited)
        except Exception as e:
            self.log_error(log, e)


    def get_work_links(self, link: str, metadata: bool) -> dict[str, dict]:
        
        links_list = {}
        visited_series = []

        try:
            self.get_work_links_recursive(links_list, link, visited_series, metadata)
        except Exception as e:
            console.logger.error(strings.ERROR_LINKS_LIST)
            self.log_error({'message': strings.ERROR_LINKS_LIST}, e)
        except KeyboardInterrupt:
            console.logger.info(strings.INFO_LINKS_LIST_CANCELED)

        return links_list


    def get_work_links_recursive(
            self, 
            links_list: dict[str, dict | None], 
            link: str, 
            visited_series: list[str], 
            metadata: bool, 
            soup: BeautifulSoup | None = None) -> None:

        if parse_text.is_work(link):
            if link not in links_list:
                if metadata and soup:
                    work_metadata = parse_soup.get_work_metadata_from_list(soup, link)
                    links_list[link] = work_metadata
                else:
                    links_list[link] = None
        elif parse_text.is_series(link):
            if link not in visited_series:
                visited_series.append(link)
                total_pages = None
                while True:
                    series_soup = self.repo.get_soup(link)
                    series_soup = self.proceed(series_soup)
                    if total_pages is None:
                        total_pages = parse_soup.get_total_pages(series_soup)
                    work_urls = parse_soup.get_work_urls(series_soup)
                    for work_url in work_urls:
                        self.get_work_links_recursive(links_list, work_url, visited_series, metadata, series_soup)
                    pagenum = parse_text.get_page_number(link)
                    if not total_pages or pagenum >= total_pages:
                        break
                    link = parse_text.get_next_page(link)
        elif strings.AO3_BASE_URL in link:
            # special case for subscriptions page - it doesn't have blurbs, so any series
            # links encountered are directly subscribed to and should always be downloaded.
            include_series = parse_text.is_subscriptions(link) or self.series
            for thesoup in self.listing_pages(link):
                urls = parse_soup.get_work_and_series_urls(thesoup, include_series)
                blurbless = parse_soup.get_work_urls_without_blurbs(thesoup, urls) if metadata else []
                listings = self.work_listings(blurbless, links_list, required=True)
                for url in urls:
                    listing = listings.get(url)
                    self.get_work_links_recursive(links_list, url, visited_series, metadata, thesoup if listing is None else listing)
        else:
            raise exceptions.InvalidLinkException(strings.ERROR_INVALID_LINK)


    def download_recursive(self, link: str, log: dict, visited: list[str], listing_soup: BeautifulSoup | None = None) -> None:

        if link in visited: return
        visited.append(link)

        if parse_text.is_work(link):
            log = {}
            self.download_work(link, log, listing_soup)
        elif parse_text.is_series(link):
            log = {}
            self.download_series(link, log, visited)        
        elif strings.AO3_BASE_URL in link:
            # special case for subscriptions page - it doesn't have blurbs, so any series
            # links encountered are directly subscribed to and should always be downloaded.
            include_series = parse_text.is_subscriptions(link) or self.series
            for thesoup in self.listing_pages(link, log, self.mark):
                urls = parse_soup.get_work_and_series_urls(thesoup, include_series)
                blurbless = parse_soup.get_work_urls_without_blurbs(thesoup, urls)
                listings = self.work_listings(blurbless, visited)
                for url in urls:
                    listing = self.get_download_listing(listings, url, visited)
                    self.download_recursive(url, log, visited, thesoup if listing is None else listing)
        else:
            raise exceptions.InvalidLinkException(strings.ERROR_INVALID_LINK)


    def listing_pages(self, link: str, log: dict | None = None, mark: bool = False) -> Iterator[BeautifulSoup]:

        total_pages = None
        failed_pages = 0

        while True:
            if not failed_pages: self.log_starting_page(link)
            if log is not None: log['link'] = link
            try:
                thesoup = self.get_listing_soup(link)
            except Exception as e:
                failed_pages += 1
                stopping = (
                    mark or total_pages is None
                    or failed_pages >= strings.AO3_LISTING_MAX_FAILED_PAGES)
                self.log_failed_page(link, e, stopping)
                if stopping: return
            else:
                if failed_pages: self.log_starting_page(link)
                failed_pages = 0
                if total_pages is None:
                    total_pages = parse_soup.get_total_pages(thesoup)
                yield thesoup
                if mark:
                    total_pages = parse_soup.get_total_pages(thesoup)
                    if not total_pages or total_pages <= 1:
                        return
                    continue
            pagenum = parse_text.get_page_number(link)
            if not total_pages or pagenum >= total_pages:
                return
            link = parse_text.get_next_page(link)
            pagenum = parse_text.get_page_number(link)
            if self.pages and pagenum == self.pages + 1:
                if self.debug: self.fileops.write_log({'link': link, 'message': strings.INFO_PAGE_LIMIT_REACHED, 'level': 'debug'})
                return
            message = strings.INFO_SKIPPED_PAGE if failed_pages else strings.INFO_FINISHED_PAGE
            level = logging.WARNING if failed_pages else logging.INFO
            console.logger.log(level, message.format(str(pagenum - 1), str(pagenum), str(total_pages)))


    def get_listing_soup(self, link: str) -> BeautifulSoup:
        return self.repo.get_soup(link, min_timeout_seconds=strings.AO3_LISTING_MIN_TIMEOUT_SECONDS)


    def log_starting_page(self, link: str) -> None:
        self.fileops.write_log({'link': link, 'message': strings.INFO_STARTING_PAGE, 'level': 'debug'})


    def log_failed_page(self, link: str, error: Exception, stopping: bool) -> None:
        message = strings.ERROR_LISTING_PAGE_STOPPED if stopping else strings.ERROR_LISTING_PAGE
        self.log_error({'link': link, 'message': message}, error)
        console.logger.warning(strings.INFO_PAGE_FAILED.format(link))
        if stopping: console.logger.warning(strings.INFO_PAGES_FAILED_STOP)


    def download_series(self, link: str, log: dict, visited: list[str]) -> None:
        """"Download all works in a series"""

        try:
            total_pages = None
            while True:
                series_soup = self.repo.get_soup(link)
                series_soup = self.proceed(series_soup)
                if total_pages is None:
                    total_pages = parse_soup.get_total_pages(series_soup)
                work_urls = parse_soup.get_work_urls(series_soup)
                if self.debug: self.fileops.write_log({'link': link, 'message': strings.INFO_STARTING_PAGE, 'level': 'debug'})
                for work_url in work_urls:
                    self.download_recursive(work_url, log, visited, series_soup)
                pagenum = parse_text.get_page_number(link)
                if not total_pages or pagenum >= total_pages:
                    break
                link = parse_text.get_next_page(link)
        except Exception as e:
            log['link'] = link
            self.log_error(log, e)


    def download_work(
            self,
            link: str,
            log: dict,
            listing_soup: BeautifulSoup | None = None,
            work_soup: BeautifulSoup | None = None) -> None:
        """Download a single work"""

        try:
            log['link'] = link
            self.try_download(link, log, listing_soup, work_soup)
        except Exception as e:
            self.log_error(log, e)
        else:
            log['success'] = True
            self.fileops.write_log(log)


    def update_work(self, link: str, log: dict, chapters: int, listing_soup: BeautifulSoup | None = None) -> None:
        """Download a single work, but only if it has more chapters than the given chapter count"""

        work_soup = None

        try:
            log['link'] = link
            current = self.get_blurb_chapters(link, listing_soup)
            if current is None:
                work_soup = self.get_work_soup(link)
                current = parse_soup.get_current_chapters(work_soup)
            if current <= chapters: return
        except Exception as e:
            self.log_error(log, e)
            return

        self.download_work(link, log, listing_soup, work_soup)


    def get_blurb_chapters(self, work_url: str, listing_soup: BeautifulSoup | None) -> int | None:
        """Get the current chapter count for a work from its listing blurb, or None if that isn't possible."""

        if listing_soup is None: return None
        blurb = parse_soup.get_work_blurb(listing_soup, work_url)
        if blurb is None: return None
        current = parse_soup.get_current_chapters(blurb)
        return current if current >= 0 else None


    def get_work_soup(self, work_url: str) -> BeautifulSoup:
        """Get the work page, proceeding through any gates"""

        # image downloads require access to the full work on a single page
        if self.images: work_url = parse_text.get_entire_work_url(work_url)

        thesoup = self.repo.get_soup(work_url)
        return self.proceed(thesoup)


    def try_download(
            self,
            work_url: str,
            log: dict,
            listing_soup: BeautifulSoup | None = None,
            work_soup: BeautifulSoup | None = None) -> None:
        """Main download logic"""

        if work_soup is None:
            if self.try_download_from_blurb(work_url, log, listing_soup): return
            work_soup = self.get_work_soup(work_url)

        title = parse_soup.get_title(work_soup, work_url, self.pattern)
        filename = parse_text.get_valid_filename(title, self.maximum)
        log['title'] = title
        if self.workskins: log['workskin'] = parse_soup.has_custom_skin(work_soup)

        for filetype in self.filetypes:
            link = parse_soup.get_download_link(work_soup, filetype)
            response = self.repo.get_book(link)
            filetype = parse_text.get_file_type(filetype)
            self.fileops.save_bytes(filename + filetype, response)

        if self.images:
            counter = 0
            imagelinks = parse_soup.get_image_links(work_soup)
            for img in imagelinks:
                if str.startswith(img, '/'): continue
                try:
                    ext = os.path.splitext(img)[1]
                    if '?' in ext: ext = ext[:ext.index('?')]
                    response = self.repo.get_book(img)
                    imagefile = filename + ' img' + str(counter).zfill(3) + ext
                    self.fileops.save_bytes(os.path.join(strings.IMAGE_FOLDER_NAME, imagefile), response)
                    counter += 1
                except Exception as e:
                    self.fileops.write_log({
                        'message': strings.ERROR_IMAGE, 'link': work_url, 'title': title, 
                        'img': img, 'error': str(e), 'stacktrace': traceback.format_exc()})

        if self.mark:
            self.repo.mark_work_as_read(work_soup, work_url)


    def try_download_from_blurb(self, work_url: str, log: dict, listing_soup: BeautifulSoup | None) -> bool:
        """Download a work using links constructed from listing blurb data. Returns False if this isn't possible."""

        if listing_soup is None: return False # no listing available
        if not self.blurb_downloads: return False

        # make sure the blurb is actually available
        blurb = parse_soup.get_work_blurb(listing_soup, work_url)
        if blurb is None: return False

        # updated_at is required in the download query string
        updated = parse_soup.get_blurb_updated_timestamp(blurb)
        if updated is None: return False

        # recreate ao3's downloaded file name to use in the download link
        metadata = parse_soup.get_filename_metadata_from_blurb(blurb, work_url)

        ao3_name = parse_text.get_download_slug(metadata['title'], metadata['worknum'])

        # construct our own file name to use when saving the file locally
        title = parse_text.get_title_from_metadata(metadata, self.pattern)
        filename = parse_text.get_valid_filename(title, self.maximum)

        for filetype in self.filetypes:
            link = parse_text.get_download_url(metadata['worknum'], ao3_name, filetype, updated)
            response = self.repo.get_book_response(link)
            if not self.is_download_response(response, filetype):
                if self.debug: self.fileops.write_log({'link': link, 'message': strings.INFO_CONSTRUCTED_LINK_REJECTED, 'level': 'debug'})
                return False
            self.fileops.save_bytes(filename + parse_text.get_file_type(filetype), response.content)

        log['title'] = title
        return True


    def can_download_from_blurb(self) -> bool:
        """Check whether the current options allow works to be downloaded without visiting the work page."""

        if self.workskins: return False # workskin status can only be determined from the work page
        if self.images: return False # images cannot be downloaded from a listing
        if self.mark: return False # mark as read requires a csrf token from the work page

        # some filename patterns require visiting the work page
        if any(f'{{{token}}}' in self.pattern for token in strings.AO3_WORK_PAGE_ONLY_TOKENS): return False

        return True


    def work_listings(self, links: Iterable[str], skip: Collection[str] = (), required: bool = False) -> WorkListings:
        """Prepare a synthetic work listing generator from the given work links. Nothing is
        requested from ao3 until a listing is asked for.

        By default the listings are an optimization for callers that can fall back to the work
        pages: a lookup is skipped when it would not save any requests, and abandoned when it takes
        longer than the work pages would. Set required to True if there is no other way of getting
        the information in the blurbs, so that every work is looked up with the normal retry rules."""

        fetch = self.get_id_search_soup if required else self.get_optional_id_search_soup
        return WorkListings(fetch, links, skip)


    def get_download_listing(self, listings: WorkListings | None, link: str, visited: list[str]) -> BeautifulSoup | None:
        """Get the listing page to download a work from, or None if there is no use for one:
        the current run cannot download from blurbs, or the work was already visited (so its
        download is about to be skipped)."""

        if listings is None or not self.blurb_downloads or link in visited: return None
        return listings.get(link)


    def get_optional_id_search_soup(self, worknums: list[str]) -> BeautifulSoup | None:
        """Get a listing page for a set of works that could be looked up individually instead.
        Returns nothing if fetching the listing page takes longer than about how long it would
        take to look up the given number work pages individually."""

        if len(worknums) < strings.AO3_ID_SEARCH_MIN_BATCH_SIZE: return None
        return self.get_id_search_soup(worknums, len(worknums) * strings.AO3_ESTIMATED_SECONDS_PER_WORK)


    def get_id_search_soup(self, worknums: list[str], max_seconds: float | None = None) -> BeautifulSoup | None:
        """Get a listing page for a set of works by searching for their work numbers. Works that
        aren't visible in search (e.g. deleted or locked) will not have a blurb on the page.
        Returns None if no listing page could be found."""

        if not self.id_search: return None

        link = parse_text.get_id_search_url(worknums)

        try:
            soup = self.repo.get_soup(link, max_seconds)
            if not parse_soup.is_work_search_results(soup):
                raise exceptions.IdSearchException(strings.ERROR_ID_SEARCH_PAGE)
            return soup
        except exceptions.IdSearchException as e:
            # ao3 answered, but not with search results; turn off id search for the rest of the run
            self.id_search = False
            console.logger.warning(strings.INFO_ID_SEARCH_FAILED)
            self.log_id_search_failure(link, strings.INFO_ID_SEARCH_FAILED, e)
        except Exception as e:
            # ao3 may just be overloaded right now; skip id search only for this batch.
            # only announced once per download, to reduce terminal noise during slow runs.
            message = strings.INFO_ID_SEARCH_SKIPPED.format(len(worknums))
            if not self.id_search_skipped: console.logger.warning(message)
            self.id_search_skipped = True
            self.log_id_search_failure(link, message, e)

        return None


    def is_download_response(self, response: requests.Response, filetype: str) -> bool:
        """Check that the response to a constructed download link contains the requested file."""

        if response.status_code != 200: return False
        if strings.AO3_DOWNLOAD_PATH not in response.url: return False
        content_type = str(response.headers.get('Content-Type', '')).lower()
        if filetype != strings.AO3_HTML_DOWNLOAD_TYPE and content_type.startswith('text/html'): return False
        return True


    def proceed(self, thesoup: BeautifulSoup) -> BeautifulSoup:
        """Check locked/deleted and proceed through explicit agreement if needed"""

        if parse_soup.is_locked(thesoup):
            raise exceptions.LockedException(strings.ERROR_LOCKED)
        if parse_soup.is_deleted(thesoup):
            raise exceptions.DeletedException(strings.ERROR_DELETED)
        if parse_soup.is_hidden(thesoup):
            raise exceptions.HiddenException(strings.ERROR_HIDDEN)
        if parse_soup.is_explicit(thesoup):
            proceed_url = parse_soup.get_proceed_link(thesoup)
            thesoup = self.repo.get_soup(proceed_url)
        return thesoup


    def log_error(self, log: dict, exception: Exception):
        log['error'] = str(exception)
        log['success'] = False
        if not isinstance(exception, exceptions.Ao3DownloaderException):
            log['stacktrace'] = ''.join(traceback.TracebackException.from_exception(exception).format())
        self.fileops.write_log(log)


    def log_id_search_failure(self, link: str, message: str, error: Exception) -> None:
        """Record a failed id search in the log file. The entry is not marked as unsuccessful,
        because that would make it look like a failed download to the rest of the script."""

        log = {'link': link, 'message': message, 'error': str(error)}
        if not isinstance(error, exceptions.Ao3DownloaderException):
            log['stacktrace'] = ''.join(traceback.TracebackException.from_exception(error).format())
        self.fileops.write_log(log)
