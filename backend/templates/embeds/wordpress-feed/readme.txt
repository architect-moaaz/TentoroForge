=== __FF_NAME__ ===
Requires at least: 5.8
Requires PHP: 7.4
Stable tag: __FF_VERSION__
License: GPLv2 or later

Shows __FF_ITEMS__ from __FF_APP__ on a WordPress site. Made by Forge.

== Installation ==

1. Plugins → Add New → Upload Plugin → choose __FF_SLUG__.zip → Install Now → Activate.
2. Make an API key in Forge: open __FF_APP__, App settings → API keys, for __FF_SIDE__,
   acting as a role that may read __FF_ITEMS__.
3. Settings → __FF_MENU__:
   * API key: paste the key. It is kept in this site's database and never shown again.
   * App address: already filled in (__FF_SITE__).
   * Save, then click "Test connection". It lists the fields the feed sends;
     "What each card shows" decides which of them a card shows.
4. Put the board on a page: add a Shortcode block containing [__FF_SHORTCODE__].
5. Optional: Appearance → Widgets → add "__FF_WIDGET__" to a sidebar.

== Shortcode ==

[__FF_SHORTCODE__]                                  the full board
[__FF_SHORTCODE__ limit="5" search="no" paging="no"]  the five newest only
[__FF_SHORTCODE__ title="…"]                        with a heading

__FF_FILTER_HELP__

== How it works ==

This site's server calls __FF_SITE____FF_PATH__ with the key in an
Authorization header, keeps the answer for a few minutes (Settings: "Keep
answers for"), and prints the list. Visitors' browsers never see the key.
No key is in this plugin's files.

== Styling ==

Everything is under .ff-* classes. Change the colour from your theme's CSS:
.ff-board, .ff-widget { --ff-accent: #0a7cff; }
