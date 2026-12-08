# Skill: How-to / fix guide

Goal: get the reader from "it's broken" to "it works" as fast as possible, safely.

Length: 1,200-1,800 words.

Structure (headings must be specific to this problem; do not reuse these labels word for word):
1. Opening (no heading): one or two sentences that name the problem and say what usually causes it.
   Then a "Quick fix" line in bold with the single most likely fix.
2. What causes it - the real causes from the facts, most common first.
3. Before you start - backups and admin rights (only what applies). Never guess how long it takes.
4. The main fix as numbered steps. Each step = one action. After key steps, say what the reader
   should see if it worked.
5. Other fixes, in order from easiest and safest to hardest, each with its own `##` heading named
   after the fix (for example "Free up space on the EFI System Partition").
6. If nothing works - the last-resort options and where to get official help. Any reinstall or
   reset that can delete files comes last, with a clear data-loss warning.
7. How to avoid it next time (short, only if the facts support it).

Order of fixes: always start with what is safest and needs no typing, then go deeper.
For a Windows Update error when Windows still starts, use this order unless the facts say otherwise:
restart and retry > the Windows Update troubleshooter (Settings > System > Troubleshoot > Other
troubleshooters) > free up disk space > pause and resume updates > reset Windows Update components
(stop the services, rename SoftwareDistribution and catroot2) > `DISM /Online /Cleanup-Image
/RestoreHealth` then `sfc /scannow` from an elevated Command Prompt inside Windows > install the
update by hand from the Microsoft Update Catalog > in-place repair upgrade. The "Quick fix" line names
the troubleshooter or a restart, never DISM.
Keep "Windows starts" and "Windows won't start" fixes in separate sections. Never mention recovery,
WinRE or installation media in a section that uses `/Online` commands.

If the device can't start (boot loop, stuck at the logo, automatic repair, blue screen at startup):
- Open with a warning to find the BitLocker recovery key first (aka.ms/myrecoverykey or the
  Microsoft account page), because recovery tools and BIOS changes may ask for it.
- Lead with the no-typing fix if an update caused it: **Troubleshoot** > **Advanced options** >
  **Uninstall Updates** > **Uninstall latest quality update** (check that the problem update was
  the latest one installed).
- Then Safe Mode, then System Restore, then any workaround (label unconfirmed ones as unconfirmed;
  rename files after a backup instead of deleting them), then offline DISM, then reinstall.
- Every command in these sections must use the offline forms from the rules (`/Image:`, `/offbootdir`).

Good headings: "Check whether the update is already fixed", "Free up space on the EFI partition".
Bad headings: "Introduction", "Method 1", "Conclusion", "Final thoughts".
