# Dungeon Map Companion Tracker

A Windows companion for the Dungeon Map Position Tracker addon in World of Warcraft Forever. Browse dungeon maps and keep your own Auctionator price history.

## Get started

Download **Dungeon-Map-Companion-Tracker-windows-x64.exe** from the [latest release](https://github.com/caioklein/Dungeon-Map-Companion-Tracker/releases/latest). For live tracking, also install the Dungeon Map Position Tracker addon. The same release includes a matching addon ZIP.

The app checks for stable releases when it opens. Use **Check for updates** to check again. It installs a verified update and restarts in place. Keep the EXE in a folder you can write to, alongside its `data` folder.

## Dungeon Maps

1. Install Dungeon Map Position Tracker in your WoW Forever `Interface\AddOns` folder and enable it in-game.
2. Run **Dungeon Map Companion Tracker.exe**. Dungeon tracking starts automatically and keeps running when you switch tabs. Use **Disable tracking** to pause it.
3. In a dungeon, open the map with **M** or type `/dmpt`. Keep the minimap visible and play in Windowed or Windowed (Fullscreen) mode.

When WoW withholds coordinates, the companion matches the visible minimap terrain and draws the player marker over the dungeon map. Blackrock Depths supports tracking in both 2D and 3D. Select your current floor if the game cannot identify it. Use 2D for Blackrock Spire when you need the companion marker. Sunken Temple's six current floors use the addon's in-game position source.

The **Dungeon** and **Floor** selectors let you browse the parchment previews while WoW is closed.

## Money Maker

1. Install and enable **Auctionator**.
2. In Money Maker, click **Select AddOns folder** and choose WoW Forever's `Interface\AddOns` folder if the app needs help finding it.
3. Run a full Auctionator scan. Type `/reload` in WoW or log out to save it. Money Maker imports saved scans automatically. **Refresh Auctionator** checks again on demand.

Click a buyout to see the price chart. Star items you want to watch, or right-click a crafted item to compare material cost with the sale price. The app keeps its own copy of the scans it imports under `data/money-maker` beside the EXE. Keep that folder when moving or replacing the EXE. If you want to archive each of several scans, let WoW save each scan before running the next one.

## Build locally

Install `requirements.txt` and PyInstaller into a Windows Python environment. Run `build.ps1` with that Python on PATH or use `-Python` to pass its path.

For a release, set the public version in `release_updater.py` and publish the standalone build as `Dungeon-Map-Companion-Tracker-windows-x64.exe` on the matching GitHub tag. The updater uses GitHub's asset checksum.

## Credits

Game terrain and item artwork are from Blizzard Entertainment. The parchment previews are by [Santiago Reyes](https://asguevara433.wixsite.com/srmaps). Terrain references include work from [Forever Dungeon Routes](https://github.com/Checkov23/ForeverDungeonRoutes) under its [MIT license](Layers/LICENSE-ForeverDungeonRoutes.txt).
