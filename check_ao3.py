"""Check the filtered listing and one EPUB in memory, without marking works read."""
from __future__ import annotations

from ao3downloader import parse_soup
from ao3downloader.ao3 import Ao3
from ao3downloader.exceptions import CloudflareException
from ao3downloader.fileio import FileOps
from ao3downloader.repo import Repository

URL = "https://archiveofourown.org/users/jiuxiao/pseuds/jiuxiao/works?fandom_id=23172234"


def main():
    files = FileOps()
    files.initialize()
    with Repository(files) as repo:
        names = {cookie.name for cookie in repo.session.cookies.jar}
        for name in ("cf_clearance", "_otwarchive_session"):
            print(f"{name}: {'已载入' if name in names else '未载入'}")
        repo.max_retries = 1
        client = Ao3(repo, files, ["EPUB"], None, False, False)
        works = {}
        client.get_work_links_recursive(works, URL, [], False)
        print(f"Unique works found: {len(works)}")
        if not works:
            raise SystemExit("No works found. Check the listing and your session.")
        first = next(iter(works))
        page = client.proceed(repo.get_soup(first))
        book = repo.get_book(parse_soup.get_download_link(page, "EPUB"))
        print(f"EPUB verified: {first} ({len(book)} bytes)")


if __name__ == "__main__":
    try:
        main()
    except CloudflareException:
        raise SystemExit("收到 Cloudflare 验证页或错误页，检查已停止。请在浏览器中确认访问状态。") from None
