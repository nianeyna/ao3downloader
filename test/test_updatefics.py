"""Tests for ao3downloader.actions.updatefics."""

from pathlib import Path
from unittest.mock import MagicMock, patch

from ao3downloader.actions import shared, updatefics


WORK_URL = 'https://archiveofourown.org/works/123'


def write_copy(folder: Path, chapters: int) -> dict[str, str]:
    """Writes the smallest HTML download that reads as an incomplete work with this many chapters."""
    path = folder / f'{chapters}.html'
    path.write_text(
        f'<div id="preface"><p class="message">'
        f'<a href="https://archiveofourown.org/">AO3</a><a href="{WORK_URL}">Work</a>'
        f'</p><div class="meta"><dl class="tags"><dd>Chapters: {chapters}/?</dd></dl></div></div>',
        encoding='utf-8')
    return {'path': str(path), 'filetype': 'HTML'}


def test_duplicate_copies_update_from_lowest_chapter_count(tmp_path: Path) -> None:
    """Counts are compared as numbers: as text, '10' would sort before '2'."""
    fics = [write_copy(tmp_path, 10), write_copy(tmp_path, 2)]

    with patch.object(updatefics, updatefics.FileOps.__name__) as fileops, \
            patch.object(updatefics, updatefics.Repository.__name__), \
            patch.object(updatefics, updatefics.Ao3.__name__) as ao3, \
            patch.object(updatefics, 'shared', MagicMock(spec=shared)) as mock_shared:
        fileops.return_value.load_logfile.return_value = []
        mock_shared.links_only.return_value = False
        mock_shared.get_files_of_type.return_value = fics

        updatefics.action()

    ao3.return_value.update.assert_called_once_with(WORK_URL, 2, ao3.return_value.work_listings.return_value)
