"""Static contract checks for PHP Telegram routing (run where no PHP runtime is installed)."""

from pathlib import Path
import re
import unittest


ROOT = Path(__file__).resolve().parents[2]
PHP_TELEGRAM = ROOT / "wp-plugin/ahangban-connector/includes/class-telegram.php"
PHP_SEARCH = ROOT / "wp-plugin/ahangban-connector/includes/class-search.php"


def _section(source: str, start: str, end: str) -> str:
    start_at = source.index(start)
    end_at = source.index(end, start_at)
    return source[start_at:end_at]


class PhpTaxonomyBrowseContractTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.source = PHP_TELEGRAM.read_text(encoding="utf-8")
        cls.search_source = PHP_SEARCH.read_text(encoding="utf-8")

    def test_php_song_cards_use_original_release_date_and_latin_digits(self):
        caption = _section(
            self.source,
            "private static function format_jalali_date(",
            "private static function artist_caption(",
        )

        self.assertIn("$date_value = self::format_jalali_date( $song['release_date'] ?? '' );", caption)
        self.assertIn("self::gregorian_to_jalali( $year, $month, $day )", caption)
        self.assertIn("return sprintf( '%04d/%02d/%02d'", caption)
        self.assertNotIn("$song['date_jalali']", caption)
        self.assertNotIn("$song['date'] ?? ''", caption)
        self.assertNotIn("'0' => '۰'", caption)

    def test_rest_exposes_release_metadata_without_replacing_post_date_sort_fields(self):
        meta_helper = _section(
            self.search_source,
            "private static function get_release_date(",
            "public static function format_post(",
        )
        post_formatter = _section(
            self.search_source,
            "public static function format_post(",
            "public static function classify_type(",
        )

        self.assertIn("array( '_tara_release_date', 'tara_release_date' )", meta_helper)
        self.assertIn("'release_date' => self::get_release_date( $id )", post_formatter)
        self.assertIn("'date'      => $post->post_date_gmt", post_formatter)
        self.assertIn("'date_jalali' => self::format_date( $post->post_date )", post_formatter)

    def test_php_start_routes_all_channel_term_deep_links_to_term_songs(self):
        start = _section(
            self.source,
            "private static function handle_start(",
            "private static function handle_song_card(",
        )

        self.assertRegex(
            start,
            r"/\^\(category\|genre\|mood\)_\(\[1-9\]\[0-9\]\{0,17\}\)\$/",
        )
        self.assertIn(
            "self::handle_browse_term_songs( $chat, $match[1], (int) $match[2], 1 )",
            start,
        )

    def test_php_start_menu_exposes_each_taxonomy_list_callback(self):
        menu = _section(
            self.source,
            "private static function main_kb(",
            "private static function reply_kb(",
        )

        for callback in ("categories:page:1", "genres:page:1", "moods:page:1"):
            with self.subTest(callback=callback):
                self.assertIn(callback, menu)

    def test_php_callback_router_matches_list_and_term_button_payloads(self):
        self.assertIn("'/^(categories|genres|moods):page:([1-9][0-9]{0,3})$/'", self.source)
        self.assertIn(
            "self::handle_browse_terms( $chat, $kind_by_list[ $match[1] ], (int) $match[2] )",
            self.source,
        )
        self.assertIn("'/^(category|genre|mood):([1-9][0-9]{0,17}):([1-9][0-9]{0,3})$/'", self.source)
        self.assertIn(
            "self::handle_browse_term_songs( $chat, $match[1], (int) $match[2], (int) $match[3] )",
            self.source,
        )

    def test_php_term_browser_uses_real_wordpress_search_methods(self):
        listing = _section(
            self.source,
            "private static function handle_browse_terms(",
            "private static function handle_browse_term_songs(",
        )
        songs = _section(
            self.source,
            "private static function handle_browse_term_songs(",
            "private static function handle_artists_list(",
        )

        self.assertIn("AhangBan_Search::get_categories()", listing)
        self.assertIn("AhangBan_Search::get_music_taxonomy_terms( $kind )", listing)
        self.assertIn("AhangBan_Search::get_category_songs( $term_id, $page, $per_page, 'oldest' )", songs)
        self.assertIn(
            "AhangBan_Search::get_music_taxonomy_songs( $kind, $term_id, $page, $per_page, 'oldest' )",
            songs,
        )


if __name__ == "__main__":
    unittest.main()
