"""Download works from ao3."""

import itertools
import os
import traceback
from typing import Callable, Collection, Iterable

import requests
from bs4 import BeautifulSoup

from ao3downloader import exceptions, parse_soup, parse_text, strings
from ao3downloader.fileio import FileOps
from ao3downloader.repo import Repository


class WorkListings:
    """Generates synthetic work listing pages based on work ids, for more efficient metadata lookups."""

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
        """Get a listing page that was requested for this work, or None if there isn't one."""

        worknum = self.get_work_number(link)
        if not worknum: return None

        if worknum in self.pending:
            del self.pending[worknum]
            others = list(itertools.islice(self.pending, strings.AO3_ID_SEARCH_BATCH_SIZE - 1))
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


    def download(self, link: str, visited: list[str] | None = None, listing_soup: BeautifulSoup | None = None) -> None:

        log = {}
        if visited is None: visited = []

        try:
            self.download_recursive(link, log, visited, listing_soup)
        except Exception as e:
            self.log_error(log, e)


    def update(self, link: str, chapters: str, listing_soup: BeautifulSoup | None = None) -> None:

        log = {}

        try:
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
            print(strings.ERROR_LINKS_LIST)
            self.log_error({'message': strings.ERROR_LINKS_LIST}, e)
        except KeyboardInterrupt:
            print(strings.INFO_LINKS_LIST_CANCELED)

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
            total_pages = None
            while True:
                self.fileops.write_log({'link': link, 'message': strings.INFO_STARTING_PAGE, 'level': 'debug'})
                thesoup = self.repo.get_soup(link)
                if total_pages is None:
                    total_pages = parse_soup.get_total_pages(thesoup)
                urls = parse_soup.get_work_and_series_urls(thesoup, include_series)
                blurbless = parse_soup.get_work_urls_without_blurbs(thesoup, urls) if metadata else []
                listings = self.metadata_listings(blurbless, links_list)
                for url in urls:
                    listing = listings.get(url)
                    self.get_work_links_recursive(links_list, url, visited_series, metadata, thesoup if listing is None else listing)
                pagenum = parse_text.get_page_number(link)
                if not total_pages or pagenum >= total_pages:
                    break
                link = parse_text.get_next_page(link)
                pagenum = parse_text.get_page_number(link)
                if self.pages and pagenum == self.pages + 1:
                    if self.debug: self.fileops.write_log({'link': link, 'message': strings.INFO_PAGE_LIMIT_REACHED, 'level': 'debug'})
                    break
                print(strings.INFO_FINISHED_PAGE.format(str(pagenum - 1), str(pagenum), str(total_pages)))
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
            total_pages = None
            while True:
                self.fileops.write_log({'link': link, 'message': strings.INFO_STARTING_PAGE, 'level': 'debug'})
                thesoup = self.repo.get_soup(link)
                if total_pages is None:
                    total_pages = parse_soup.get_total_pages(thesoup)
                urls = parse_soup.get_work_and_series_urls(thesoup, include_series)
                listings = self.download_listings(parse_soup.get_work_urls_without_blurbs(thesoup, urls), visited)
                for url in urls:
                    listing = listings.get(url)
                    self.download_recursive(url, log, visited, thesoup if listing is None else listing)
                if not self.mark:
                    pagenum = parse_text.get_page_number(link)
                    if not total_pages or pagenum >= total_pages:
                        break
                    link = parse_text.get_next_page(link)
                    pagenum = parse_text.get_page_number(link)
                    if self.pages and pagenum == self.pages + 1:
                        if self.debug: self.fileops.write_log({'link': link, 'message': strings.INFO_PAGE_LIMIT_REACHED, 'level': 'debug'})
                        break
                    print(strings.INFO_FINISHED_PAGE.format(str(pagenum - 1), str(pagenum), str(total_pages)))
                else:
                    total_pages = parse_soup.get_total_pages(thesoup)
                    if not total_pages or total_pages <= 1:
                        break
        else:
            raise exceptions.InvalidLinkException(strings.ERROR_INVALID_LINK)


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


    def update_work(self, link: str, log: dict, chapters: str, listing_soup: BeautifulSoup | None = None) -> None:
        """Download a single work, but only if it has more chapters than the given chapter count"""

        work_soup = None

        try:
            log['link'] = link
            current = self.get_blurb_chapters(link, listing_soup)
            if current is None:
                work_soup = self.get_work_soup(link)
                current = parse_soup.get_current_chapters(work_soup)
            if int(current) <= int(chapters): return
        except Exception as e:
            self.log_error(log, e)
            return

        self.download_work(link, log, listing_soup, work_soup)


    def get_blurb_chapters(self, work_url: str, listing_soup: BeautifulSoup | None) -> str | None:
        """Get the current chapter count for a work from its listing blurb, or None if that isn't possible."""

        if listing_soup is None: return None
        blurb = parse_soup.get_work_blurb(listing_soup, work_url)
        if blurb is None: return None
        current = parse_soup.get_current_chapters(blurb)
        return current if current.isdigit() else None


    def get_work_soup(self, work_url: str) -> BeautifulSoup:
        """Get the work page, proceeding through any gates"""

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

        thesoup = work_soup

        pattern = self.fileops.get_ini_value(strings.INI_NAME_PATTERN, strings.INI_DEFAULT_NAME_PATTERN)
        maximum = self.fileops.get_ini_value_integer(strings.INI_NAME_LENGTH, strings.INI_DEFAULT_NAME_LENGTH)
        title = parse_soup.get_title(thesoup, work_url, pattern)
        filename = parse_text.get_valid_filename(title, maximum)
        log['title'] = title
        if self.workskins: log['workskin'] = parse_soup.has_custom_skin(thesoup)

        for filetype in self.filetypes:
            link = parse_soup.get_download_link(thesoup, filetype)
            response = self.repo.get_book(link)
            filetype = parse_text.get_file_type(filetype)
            self.fileops.save_bytes(filename + filetype, response)

        if self.images:
            counter = 0
            imagelinks = parse_soup.get_image_links(thesoup)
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
            self.repo.mark_work_as_read(thesoup, work_url)


    def try_download_from_blurb(self, work_url: str, log: dict, listing_soup: BeautifulSoup | None) -> bool:
        """Download a work using links constructed from listing blurb data. Returns False if this isn't possible."""

        if listing_soup is None: return False # no listing available
        if not self.can_download_from_blurb(): return False

        pattern = self.fileops.get_ini_value(strings.INI_NAME_PATTERN, strings.INI_DEFAULT_NAME_PATTERN)

        # make sure the blurb is actually available
        blurb = parse_soup.get_work_blurb(listing_soup, work_url)
        if blurb is None: return False

        # updated_at is required in the download query string
        updated = parse_soup.get_blurb_updated_timestamp(blurb)
        if updated is None: return False

        # recreate ao3's downloaded file name to use in the download link
        metadata = parse_soup.get_work_metadata_from_blurb(blurb, work_url)

        ao3_name = parse_text.get_download_slug(metadata['title'], metadata['worknum'])

        # construct our own file name to use when saving the file locally
        maximum = self.fileops.get_ini_value_integer(strings.INI_NAME_LENGTH, strings.INI_DEFAULT_NAME_LENGTH)
        title = parse_text.get_title_from_metadata(metadata, pattern)
        filename = parse_text.get_valid_filename(title, maximum)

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
        pattern = self.fileops.get_ini_value(strings.INI_NAME_PATTERN, strings.INI_DEFAULT_NAME_PATTERN)
        if any(f'{{{token}}}' in pattern for token in strings.AO3_WORK_PAGE_ONLY_TOKENS): return False

        return True


    def work_listings(self, links: Iterable[str], skip: Collection[str] = ()) -> WorkListings:
        """Prepare a synthetic work listing generator from the given work links, for callers
        that can fall back to the work pages for any works that don't get a listing."""

        return WorkListings(self.get_optional_id_search_soup, links, skip)


    def download_listings(self, links: Iterable[str], skip: Collection[str] = ()) -> WorkListings:
        """Prepare a synthetic work listing generator from the given work links,
        or an empty generator if the current run cannot make use of work blurbs."""

        return self.work_listings(links if self.can_download_from_blurb() else [], skip)


    def metadata_listings(self, links: Iterable[str], skip: Collection[str] = ()) -> WorkListings:
        """Prepare a synthetic work listing generator from the given work links, for callers
        that have no other way of getting the information in the blurbs."""

        return WorkListings(self.get_id_search_soup, links, skip)


    def get_optional_id_search_soup(self, worknums: list[str]) -> BeautifulSoup | None:
        """Get a listing page for a set of works that could be looked up individually instead. The search
        is then only worth as much time (and as many requests) as looking them up individually would cost."""

        if len(worknums) < strings.AO3_ID_SEARCH_MIN_BATCH_SIZE: return None
        return self.get_id_search_soup(worknums, len(worknums) * strings.AO3_ID_SEARCH_SECONDS_PER_WORK)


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
            self.report_id_search_failure(link, strings.INFO_ID_SEARCH_FAILED, e)
        except Exception as e:
            # ao3 may just be overloaded right now; skip id search only for this batch
            self.report_id_search_failure(link, strings.INFO_ID_SEARCH_SKIPPED.format(len(worknums)), e)

        return None


    def report_id_search_failure(self, link: str, message: str, error: Exception) -> None:
        print(message)
        self.fileops.write_log({
            'link': link, 'message': message, 'error': str(error),
            'stacktrace': ''.join(traceback.TracebackException.from_exception(error).format())})


    def is_download_response(self, response: requests.Response, filetype: str) -> bool:
        """Check that the response to a constructed download link contains the requested file."""

        if response.status_code != 200: return False
        if '/downloads/' not in response.url: return False
        content_type = str(response.headers.get('Content-Type', '')).lower()
        if filetype != 'HTML' and content_type.startswith('text/html'): return False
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
