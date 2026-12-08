from ao3downloader import strings
from ao3downloader.actions import shared
from ao3downloader.ao3 import Ao3
from ao3downloader.fileio import FileOps
from ao3downloader.repo import Repository

from tqdm import tqdm

def action():
    fileops = FileOps()
    with Repository(fileops) as repo:

        filetypes = shared.download_types(fileops)
        images = shared.images()
        path = shared.links_file()
        
        with open(path) as f:
            links = [x.strip() for x in f.readlines()]

        shared.ao3_login(repo, fileops)

        visited = shared.visited(fileops, filetypes)

        print(strings.AO3_INFO_DOWNLOADING)

        ao3 = Ao3(repo, fileops, filetypes, 0, True, images)
        listings = ao3.download_listings(links, visited)

        for link in tqdm(links):
            ao3.download(link, visited, None if link in visited else listings.get(link))
