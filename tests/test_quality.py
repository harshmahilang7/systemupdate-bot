import shutil
import sqlite3
from pathlib import Path
from types import SimpleNamespace

import pytest

from sysupdate.publish.html import to_html
from sysupdate.quality import facts, originality
from sysupdate.research.brief import quote_in_source, _norm
from sysupdate.store import Store
from sysupdate.write.polish import polish

ROOT = Path(__file__).resolve().parent.parent


def fake_brief(source_text):
    return SimpleNamespace(source_texts=[source_text], facts=[], topic="Windows 11 error 0x800f0922",
                           key_phrase="windows 11 error 0x800f0922")


# ---------------------------------------------------------------- HTML

def test_html_renders_table_code_and_steps():
    md = """Intro paragraph.
1. Open **Settings**.
   You should see the Windows Update page.
2. Run this command:

    ```
    DISM /Online /Cleanup-Image /RestoreHealth
    ```

| Option | Works |
|---|---|
| Reset | Yes |

See [Microsoft](https://learn.microsoft.com/x).
"""
    html = to_html(md, "https://systemupdate.in")
    assert "<table>" in html and "|---|" not in html
    assert "<ol>" in html and html.count("<ol>") == 1          # one list, not one per step
    assert "<code>" in html and "```" not in html
    assert 'target="_blank"' in html


def test_html_code_block_inside_step_and_nested_bullets():
    md = ("8. Run the DISM health scan:\n\n   ```cmd\n   DISM /Online /Cleanup-Image /RestoreHealth\n   ```\n"
          "   *DISM repairs the component store.*\n9. Delete files:\n   - Click **Temporary files**\n"
          "   - Empty the Recycle Bin\n")
    html = to_html(md, "https://systemupdate.in")
    assert "<pre><code>DISM /Online" in html and "cmd" not in html.split("<pre>")[1][:20]
    assert html.count("<ol") == 1 and "<ul>" in html


def test_polish_removes_dangling_asterisk():
    assert polish("   Then browse to the driver you downloaded.*\n").strip() == "Then browse to the driver you downloaded."
    assert polish("*Visit the page and save the file.*\n").strip() == "*Visit the page and save the file.*"


def test_focus_phrase_gets_title_casing_and_loses_bold():
    from sysupdate.write.polish import fix_focus_phrase
    md = "The iPhone shows **iphone update error 4000** when iTunes fails.\n"
    out = fix_focus_phrase(md, "iphone update error 4000", "Fix iPhone Update Error 4000 Quickly")
    assert out == "The iPhone shows iPhone Update Error 4000 when iTunes fails.\n"


# ---------------------------------------------------------------- facts

def test_fact_check_flags_invented_kb_and_first_person():
    src = "Microsoft confirmed KB5089549 fails with error 0x800f0922 when the EFI partition is full."
    corpus = facts.build_corpus(fake_brief(src), {"focus_keyword": "error 0x800f0922"})
    md = ("## Fix\n\nKB5089549 can fail with error 0x800f0922. "
          "Install KB5029385 to fix it. I ran into this on my laptop.\n")
    issues = facts.find_issues(md, corpus)
    flagged = {t for i in issues for t in i["unsupported"]}
    assert "KB5029385" in flagged
    assert "KB5089549" not in flagged
    assert any(i["first_person"] for i in issues)


def test_fact_check_ignores_code_and_sources():
    corpus = facts.build_corpus(fake_brief("nothing here"), {"focus_keyword": "x"})
    md = "## Steps\n\n```\nnet stop wuauserv 12345\n```\n\n## Sources\n\n- [Site: Build 26100.123](https://a.b)\n"
    assert facts.find_issues(md, corpus) == []


# ---------------------------------------------------------------- originality

def test_originality_flags_copied_sentence():
    src = ("The update may fail to install because the EFI System Partition does not have enough free "
           "space to stage the boot files required by the new servicing stack on affected devices.")
    md = ("## Cause\n\nThe update may fail to install because the EFI System Partition does not have enough "
          "free space to stage the boot files.\n")
    overlap, copied = originality.measure(md, [src], run=12)
    assert copied and overlap > 0.3


def test_originality_passes_rewritten_text():
    src = "The update may fail to install because the EFI System Partition does not have enough free space."
    md = "## Cause\n\nA full EFI partition is the usual reason this patch will not install.\n"
    _, copied = originality.measure(md, [src], run=12)
    assert not copied


# ---------------------------------------------------------------- research quote check

def test_quote_must_exist_in_source():
    text = _norm("Microsoft says the issue is resolved in KB5089573, released on May 27.")
    assert quote_in_source("the issue is resolved in KB5089573", text)
    assert not quote_in_source("the issue affects all Windows 10 devices worldwide", text)


# ---------------------------------------------------------------- polish

def test_polish_removes_filler_and_uk_spelling():
    out = polish("It's worth noting that you should optimise the colour settings. In conclusion, restart.\n")
    assert "worth noting" not in out and "optimize" in out and "color" in out
    assert out.startswith("You should")


# ---------------------------------------------------------------- fact markers, KB numbers, commands

def test_polish_strips_fact_markers():
    out = polish("Microsoft defines it as a failure【F2】. It conflicts [F9, F10] with apps (see F11).\n")
    assert "F2" not in out and "F9" not in out and "F11" not in out and "【" not in out
    assert out.strip() == "Microsoft defines it as a failure. It conflicts with apps."


def test_gate_regex_catches_markers():
    from sysupdate.write.polish import MARKER_RE
    assert MARKER_RE.search("see F11 for details") and MARKER_RE.search("text 【F3】")
    assert not MARKER_RE.search("Press F11 to go full screen.")


def test_fact_check_flags_malformed_long_kb():
    corpus = facts.build_corpus(fake_brief("KB5132061 causes a boot loop"), {"focus_keyword": "x"})
    issues = facts.find_issues("## Help\n\nContact support about KB5135132061 today.\n", corpus)
    assert any("KB5135132061" in t for i in issues for t in i["unsupported"])


def test_commands_flag_online_dism_in_boot_loop_guide():
    from sysupdate.quality import commands
    md = ("Your PC is stuck in a boot loop.\n\n## Repair Windows from the recovery environment\n\n"
          "1. Open **Troubleshoot** > **Advanced options** > **Command Prompt**.\n"
          "2. Run `DISM /Online /Cleanup-Image /RestoreHealth`.\n"
          "3. Run `DISM /Online /Remove-Package /PackageName:KB5132061`.\n\n"
          "## Use System Restore\n\nPress Shift + Restart at the boot logo.\n")
    issues = commands.check(md, "KB5132061 boot loop fix")
    text = " | ".join(issues)
    assert "DISM /Online" in text and "PackageName" in text and "Shift + Restart" in text
    assert "BitLocker" in text and "Uninstall Updates" in text


def test_commands_flag_service_commands_in_winre_and_focus_casing():
    from sysupdate.quality import commands
    from sysupdate.write.polish import fix_focus_phrase
    md = ("## Disable the driver\n\n1. Boot into Safe Mode or the Windows Recovery Environment.\n"
          "2. Run `sc config PxHlpa64 start= disabled`.\n")
    assert any("sc/net" in i for i in commands.check(md, "Fix Windows update error 0x800f0922"))
    out = fix_focus_phrase("The windows 11 boot loop after KB5132061 happens.\n",
                           "windows 11 boot loop after kb5132061", "How to Fix Windows 11 Boot Loop After KB5132061")
    assert out.startswith("The Windows 11 Boot Loop After KB5132061")


def test_commands_ignore_settings_troubleshooter():
    from sysupdate.quality import commands
    md = ("## What causes this error\n\n- Go to Settings > System > Sound > Troubleshoot.\n"
          "- Restart the service with `net stop audiosrv` and `net start audiosrv`.\n")
    assert commands.check(md, "How to fix Windows 11 audio not working on laptop") == []


def test_commands_allow_online_dism_in_normal_guide_and_safe_mode():
    from sysupdate.quality import commands
    normal = "## Repair system files\n\nRun `DISM /Online /Cleanup-Image /RestoreHealth` as admin.\n"
    assert commands.check(normal, "Fix Windows Update error 0x800f0922") == []
    good = ("Find your BitLocker recovery key first.\n\n## Uninstall the latest quality update\n\n"
            "Choose **Uninstall latest quality update**.\n\n## Repair files in Safe Mode\n\n"
            "In Safe Mode, run `DISM /Online /Cleanup-Image /RestoreHealth`.\n\n"
            "## Repair offline from WinRE\n\nRun `DISM /Image:C:\\ /Cleanup-Image /RestoreHealth` and "
            "`sfc /scannow /offbootdir=C:\\ /offwindir=C:\\Windows`.\n")
    assert commands.check(good, "Windows 11 boot loop after KB5132061") == []


# ---------------------------------------------------------------- research

def test_bing_links_are_unwrapped():
    from sysupdate.research.search import unwrap_bing
    href = ("https://www.bing.com/ck/a?!&amp;&amp;p=x&amp;u=a1aHR0cHM6Ly93d3cuaG93dG8tY29ubmVjdC5jb20va2I1"
            "MTMyMDYxLWJvb3QtbG9vcC8&amp;ntb=1")
    assert unwrap_bing(href) == "https://www.howto-connect.com/kb5132061-boot-loop/"


def test_query_variants_and_official_seeds():
    from sysupdate.research.search import official_seeds, query_variants, english_url
    vs = [v for v, _ in query_variants("KB5132061 boot loop", "windows")]
    assert "KB5132061 known issues" in vs and any("site:support.microsoft.com" in v for v in vs)
    assert official_seeds("KB5132061 boot loop") == ["https://support.microsoft.com/help/5132061"]
    assert english_url("https://support.microsoft.com/de-de/topic/x").startswith(
        "https://support.microsoft.com/en-us/")


def test_fact_confidence_and_dominant_source():
    from sysupdate.research.brief import Brief, Fact, confidence_of, source_key
    off = {"https://support.microsoft.com/a"}
    assert confidence_of(Fact("", "t", "q", "k", ["https://support.microsoft.com/a"]), off) == "confirmed"
    assert confidence_of(Fact("", "t", "q", "k", ["https://neowin.net/a", "https://betanews.com/b"]), off) == "reported"
    assert confidence_of(Fact("", "t", "q", "k", ["https://howto-connect.com/a"]), off) == "single"
    assert source_key("https://learn.microsoft.com/en-us/answers/questions/1") != \
        source_key("https://learn.microsoft.com/en-us/windows/x")
    b = Brief(topic="t", key_phrase="t", platform="windows", label="fix", region="usa",
              sources=[{"url": "https://howto-connect.com/a", "site": "howto-connect", "official": False}])
    b.facts = [Fact(f"F{i}", f"fact {i}", "q", "k", ["https://howto-connect.com/a"]) for i in range(3)]
    assert b.dominant_source() == ("howto-connect", 1.0)
    assert "[F1]" not in b.facts_block(show_ids=False) and "attribute it" in b.facts_block(show_ids=False)


def test_overpromising_meta_is_toned_down():
    from sysupdate.write.outline import tone_down
    assert tone_down("Fix the KB5132061 boot loop with proven steps") == "Fix the KB5132061 boot loop with steps to try"
    assert "guaranteed" not in tone_down("Guaranteed fix for error 0x800f0922").lower()


# ---------------------------------------------------------------- review step

class FakeLLM:
    def __init__(self, review_replies, fix_text="## Uninstall the update\n\nOpen **Uninstall Updates**.\n"):
        self.review_replies, self.fix_text, self.calls = list(review_replies), fix_text, []

    def json(self, system, user, **kw):
        self.calls.append(("json", kw.get("role")))
        return self.review_replies.pop(0)

    def complete(self, system, user, **kw):
        self.calls.append(("complete", kw.get("role")))
        return self.fix_text


def _brief():
    from sysupdate.research.brief import Brief
    return Brief(topic="KB5132061 boot loop", key_phrase="kb5132061 boot loop", platform="windows",
                 label="fix", region="usa")


def test_review_fixes_only_the_quoted_section_and_keeps_sources():
    from sysupdate.quality import critic
    md = ("Intro.\n\n## Uninstall the update\n\nChoose KB5132061 from the list of updates.\n\n"
          "## Safe Mode\n\nRestart into Safe Mode.\n\n## Sources\n\n- [Microsoft](https://support.microsoft.com/x)\n")
    first = {"findings": [{"severity": "certain", "category": "steps", "quote": "Choose KB5132061 from the list",
                           "problem": "WinRE shows no list of updates", "fix": "Say Uninstall latest quality update"}]}
    llm = FakeLLM([first, {"findings": [], "summary": "ok"}])
    out, remaining, info = critic.run(llm, md, outline={"title": "t", "meta_description": "m"}, brief=_brief(),
                                      article_type="howto", today="November 30, 2026")
    assert info["fixed_sections"] == 1 and remaining == []
    assert "from the list" not in out and "Restart into Safe Mode." in out
    assert out.rstrip().endswith("(https://support.microsoft.com/x)")
    assert ("json", "critic") in llm.calls


def test_review_fix_that_adds_a_bad_command_is_rejected():
    from sysupdate.quality import critic
    md = "Intro.\n\n## Repair offline from WinRE\n\nRun `DISM /Image:C:\\ /Cleanup-Image /RestoreHealth`.\n"
    finding = {"findings": [{"severity": "certain", "category": "steps", "quote": "DISM /Image:C:\\ /Cleanup-Image",
                             "problem": "wrong path", "fix": "use /Online"}]}
    bad = "## Repair offline from WinRE\n\nRun `DISM /Online /Cleanup-Image /RestoreHealth`.\n"
    out, n = critic.apply_fixes(FakeLLM([], fix_text=bad), md, finding["findings"], _brief(), "howto",
                                topic="Windows 11 boot loop after KB5132061")
    assert n == 0 and "/Image:C:\\" in out and "/Online" not in out


def test_review_failure_does_not_block_or_change_text():
    from sysupdate.quality import critic

    class Broken(FakeLLM):
        def json(self, *a, **k):
            raise RuntimeError("413 too large")
    md = "Intro.\n\n## Step\n\nDo it.\n"
    out, remaining, info = critic.run(Broken([]), md, outline={"title": "t"}, brief=_brief(),
                                      article_type="howto", today="x")
    assert out == md and remaining == [] and "413" in info["error"]


def test_html_to_md_keeps_headings_and_code_for_audit():
    from sysupdate.modes.review import html_to_md
    from sysupdate.quality import critic
    html = ("<p>PC stuck? Fix it.</p><h2>Repair from WinRE</h2><ol><li>Open <strong>Troubleshoot</strong> &gt; "
            "<strong>Advanced options</strong>.</li><li>Run <code>DISM /Online /Cleanup-Image /RestoreHealth</code>"
            " 【F2】</li></ol>")
    md = html_to_md(html)
    assert "## Repair from WinRE" in md and "`DISM /Online" in md and "Troubleshoot > " in md
    issues = " | ".join(critic.deterministic(md, "Fix Windows 11 boot loop after KB5132061"))
    assert "DISM /Online" in issues and "marker" in issues and "BitLocker" in issues


# ---------------------------------------------------------------- store

def test_store_migration_keeps_rows(tmp_path):
    src = ROOT / "posts.db"
    if not src.exists():
        pytest.skip("no posts.db")
    db = tmp_path / "posts.db"
    shutil.copy2(src, db)
    before = sqlite3.connect(db).execute("SELECT COUNT(*) FROM posts").fetchone()[0]
    store = Store(db)
    after = sqlite3.connect(db).execute("SELECT COUNT(*) FROM posts").fetchone()[0]
    assert before == after
    assert (tmp_path / "posts.db.bak").exists() or store._has_column("posts", "gate_passed")
    assert store._has_column("posts", "article_type")


def test_duplicate_detection(tmp_path):
    store = Store(tmp_path / "t.db")
    store.add_post({"title": "How to Fix Windows 11 Update Error 0x800f0922", "slug": "a",
                    "primary_keyword": "x", "region": "usa"})
    assert store.find_duplicate("Fix Windows 11 update error 0x800f0922 fast", "usa")
    assert store.find_duplicate("Fix Windows 11 update error 0x800f0922 fast", "india") is None
    assert store.find_duplicate("Chrome adds tab groups on Android", "usa") is None
    # different error code = different article
    assert store.find_duplicate("Fix Windows Update error 0xc1900101 in Windows 11", "usa") is None
