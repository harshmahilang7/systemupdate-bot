"""Curated feed list. One entry per source (no duplicates). `official` sources count as primary.

platform: windows | android | apple | mac | security | browser | linux | office | hardware | general
regions:  feeds tagged for one region are only used for that region; untagged feeds apply to all.
"""

FEEDS = [
    # --- Official / primary sources ---
    {"url": "https://www.cisa.gov/cybersecurity-advisories/all.xml", "site": "CISA",
     "platform": "security", "official": True},
    {"url": "https://blogs.windows.com/feed/", "site": "Windows Blog",
     "platform": "windows", "official": True},
    {"url": "https://chromereleases.googleblog.com/feeds/posts/default", "site": "Chrome Releases",
     "platform": "browser", "official": True},
    {"url": "https://blog.mozilla.org/feed/", "site": "Mozilla Blog",
     "platform": "browser", "official": True},
    {"url": "https://techcommunity.microsoft.com/t5/s/gxcuf89792/rss/board?board.id=Windows-ITPro-blog",
     "site": "Windows IT Pro Blog", "platform": "windows", "official": True},
    {"url": "https://www.microsoft.com/en-us/security/blog/feed/", "site": "Microsoft Security Blog",
     "platform": "security", "official": True},
    {"url": "https://news.samsung.com/global/feed", "site": "Samsung Newsroom",
     "platform": "android", "official": True},
    {"url": "https://developer.apple.com/news/rss/news.rss", "site": "Apple Developer News",
     "platform": "apple", "official": True},
    {"url": "https://android-developers.googleblog.com/feeds/posts/default", "site": "Android Developers Blog",
     "platform": "android", "official": True},
    {"url": "https://blog.google/products/android/rss/", "site": "Google Android Blog",
     "platform": "android", "official": True},
    {"url": "https://www.apple.com/newsroom/rss-feed.rss", "site": "Apple Newsroom",
     "platform": "apple", "official": True},
    {"url": "https://ubuntu.com/blog/feed", "site": "Ubuntu Blog", "platform": "linux", "official": True},

    # --- Windows / Microsoft ---
    {"url": "https://www.bleepingcomputer.com/feed/", "site": "BleepingComputer", "platform": "windows"},
    {"url": "https://www.neowin.net/news/rss/", "site": "Neowin", "platform": "windows"},
    {"url": "https://www.ghacks.net/feed/", "site": "gHacks", "platform": "windows"},
    {"url": "https://www.windowscentral.com/feeds.xml", "site": "Windows Central", "platform": "windows"},
    {"url": "https://www.thewindowsclub.com/feed", "site": "TheWindowsClub", "platform": "windows"},
    {"url": "https://www.askwoody.com/feed/", "site": "AskWoody", "platform": "windows"},

    # --- Security ---
    {"url": "https://www.securityweek.com/feed/", "site": "SecurityWeek", "platform": "security"},
    {"url": "https://feeds.feedburner.com/TheHackersNews", "site": "The Hacker News", "platform": "security"},
    {"url": "https://krebsonsecurity.com/feed/", "site": "Krebs on Security", "platform": "security"},
    {"url": "https://www.darkreading.com/rss.xml", "site": "Dark Reading", "platform": "security"},
    {"url": "https://www.helpnetsecurity.com/feed/", "site": "Help Net Security", "platform": "security"},

    # --- Android / Google ---
    {"url": "https://9to5google.com/feed/", "site": "9to5Google", "platform": "android"},
    {"url": "https://www.androidpolice.com/feed/", "site": "Android Police", "platform": "android"},
    {"url": "https://www.androidcentral.com/feeds.xml", "site": "Android Central", "platform": "android"},
    {"url": "https://www.sammobile.com/feed/", "site": "SamMobile", "platform": "android"},
    {"url": "https://www.androidauthority.com/feed/", "site": "Android Authority", "platform": "android"},

    # --- Apple ---
    {"url": "https://9to5mac.com/feed/", "site": "9to5Mac", "platform": "apple"},
    {"url": "https://www.macrumors.com/macrumors.xml", "site": "MacRumors", "platform": "apple"},
    {"url": "https://appleinsider.com/rss/news/", "site": "AppleInsider", "platform": "apple"},
    {"url": "https://www.macworld.com/feed", "site": "Macworld", "platform": "mac"},

    # --- Linux ---
    {"url": "https://www.omgubuntu.co.uk/feed", "site": "OMG! Ubuntu", "platform": "linux"},
    {"url": "https://www.phoronix.com/rss.php", "site": "Phoronix", "platform": "linux"},

    # --- General tech (US) ---
    {"url": "https://arstechnica.com/feed/", "site": "Ars Technica", "platform": "general"},
    {"url": "https://www.theverge.com/rss/index.xml", "site": "The Verge", "platform": "general"},
    {"url": "https://www.theregister.com/headlines.atom", "site": "The Register", "platform": "general"},
    {"url": "https://www.zdnet.com/news/rss.xml", "site": "ZDNET", "platform": "general"},
    {"url": "https://www.tomshardware.com/feeds/all", "site": "Tom's Hardware", "platform": "hardware"},
    {"url": "https://www.howtogeek.com/feed/", "site": "How-To Geek", "platform": "general"},
    {"url": "https://www.xda-developers.com/feed/", "site": "XDA Developers", "platform": "general"},
    {"url": "https://www.pcworld.com/feed", "site": "PCWorld", "platform": "general"},
    {"url": "https://www.tomsguide.com/feeds/all", "site": "Tom's Guide", "platform": "general"},

    # --- India (used only with --region india) ---
    {"url": "https://www.gadgets360.com/rss/news", "site": "Gadgets 360", "platform": "general",
     "regions": ["india"]},
    {"url": "https://www.beebom.com/feed/", "site": "Beebom", "platform": "general", "regions": ["india"]},
]

# Domains whose pages count as official confirmation.
OFFICIAL_DOMAINS = (
    "microsoft.com", "windows.com", "cisa.gov", "nist.gov", "mitre.org", "googleblog.com",
    "google.com", "blog.google", "android.com", "apple.com", "mozilla.org", "chromium.org", "ubuntu.com",
    "samsung.com", "intel.com", "amd.com", "nvidia.com",
)


def feeds_for(region: str):
    return [f for f in FEEDS if not f.get("regions") or region in f["regions"]]


def is_official(url: str) -> bool:
    from urllib.parse import urlparse
    host = urlparse(url).netloc.lower()
    return any(host == d or host.endswith("." + d) for d in OFFICIAL_DOMAINS)
