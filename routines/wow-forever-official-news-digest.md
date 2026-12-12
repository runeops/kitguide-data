# Routine: WoW Forever official news digest
- id: wow-forever-official-news-digest
- schedule: CRON_TZ=America/Chicago 0 17 * * * (flexible ±15 min)
- delivers to: the owner's Waypoint chat

## Saved prompt (copied 2026-11-23)

Keep the owner informed about official World of Warcraft Forever news (Blizzard's official game, live since Nov 4, 2026). Use only official Blizzard sources for WoW Forever: Blizzard news articles for Forever (news.blizzard.com, including the Forever hotfixes lists, patch notes, raid/PvP/Legacy/season announcements), worldofwarcraft.blizzard.com Forever pages, official Blizzard forum blue posts about Forever, and Blizzard's official WoW X accounts when they post about Forever. ForeverDB's /feed.xml and its Blizzard-posts mirror may be used only to discover official posts; always read and cite the official source itself. Ignore retail and Classic Era content unless it explicitly applies to Forever.

Also cover podcasts, interviews and livestreams where Blizzard WoW Forever developers speak. For each new episode, get a transcript (published transcript, or captions as text only, e.g. yt-dlp skip-download subtitle options). Pull out what developers said that matters for the owner's play. Quote word for word with approximate timestamps, name the speaker only if the source names them, and label these as interview statements, not official rulings. If no transcript can be obtained, say so in one line. Save transcripts under official-news/transcripts/.

Track what has been reported in the news_seen table of waypoint.db (url, title, kind, published_at, content_hash for living pages). Append rows only. Summarize only what matters for the owner's play: gear and item level, weekly items, professions and gold, leveling and talents, dates/deadlines. No Great Vault or Mythic+ assumptions.

Format: short and scannable (ADHD). One-line 'what you should know', up to 5 bullets with links and publish dates in CT, plus up to 3 developer-interview highlights. Flag anything that changes what he should do this week at the top. Save each digest to official-news/ as a dated markdown file. If nothing new, send nothing.
