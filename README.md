# MC Sync
1. PC: `python pc/mcsync_pc.py` (初回にWindowsファイアウォールを許可 / プライベートネットワーク)
   表示されるIP:ポートとトークンをiPhoneアプリに入力
2. IPA: このフォルダをGitHubにpush → Actions → Build IPA → Artifacts から MCSync.ipa
   → Sideloadly / AltStore 等で署名してiPhoneへ
3. iPhone: アプリでMinecraftの com.mojang フォルダを選択 → 同期

Create By Claude

Idea By Me
