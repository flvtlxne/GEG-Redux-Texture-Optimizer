# texopt — texture optimizer for 7.62: Hard Life (GEG Redux)

texopt compresses the large uncompressed item textures of a mod into DXT
(BC1/BC3) and can install DXVK. The game is 32-bit and runs into its 4 GB
address space limit: with big mods such as GEG Redux it crashes when the
shop is opened (`shop`) and in long sessions, with `hr=0x8007000E` (out of
memory) or `DynMaps` errors.

Results on GEG Redux (December 2026):

- 640 item textures: 2.74 GB → 0.34 GB on disk, roughly 10 times less in
  memory;
- the shop with every item loads completely (together with DXVK);
- items look almost the same: 2048 textures are scaled down to 1024, which
  is enough for the inventory and the third-person view.

## How it differs from other optimizers

- **It only touches the mod's item textures** (`Data\MEDIA\ITEMS`). Terrain,
  blend maps, the interface and the game's own archives are left alone, so
  there are no black squares on the ground.
- It only processes uncompressed TGA files of 1024 and larger whose sides are
  powers of two. Already compressed DDS files, small textures and textures
  with unusual sizes are skipped.
- Transparency is preserved: textures with an alpha channel are compressed to
  DXT5, the rest to DXT1.
- File names stay the same, so no model or config changes are needed.
- The original of every file is saved before it is replaced; one command
  restores everything. If the run is interrupted, running it again continues
  where it stopped.

## Usage

1. Close the game.
2. Put `texopt.exe` into the game folder (next to `HLA.exe`) and double-click
   it. It finds `Mods\GEG Redux` and compresses the textures.
3. Start the game and check the items.

Commands (from a console in the game folder):

```
texopt                     compress textures (same as texopt optimize)
texopt optimize --dry-run  only show what would be processed
texopt status              how much is compressed, whether DXVK is installed
texopt restore             bring back the original textures
texopt clean               delete the saved originals (restore becomes impossible)
texopt dxvk install        install DXVK (32-bit) and dxvk.conf
texopt dxvk remove         remove DXVK
```

Common options (written before the command):

```
--game "<game folder>"   if texopt is not in the game folder
--mod "<mod folder>"     another mod in Mods (default: GEG Redux)
--dirs MEDIA/ITEMS ...   which folders inside the mod's Data to process
--max-size 1024          size to scale large textures down to
--min-size 1024          smallest texture size to process
```

The originals are kept in `Mods\GEG Redux\_texopt_backup`. After a mod update,
run `texopt restore` first (or reinstall the mod from scratch), then run
`texopt` again.

## DXVK

[DXVK](https://github.com/doitsujin/dxvk) translates DirectX 9 to Vulkan and
saves address space in 32-bit games by keeping textures outside the game
process. Together with the compressed textures it removes the shop crashes.

`texopt dxvk install` downloads DXVK 3.2.1 from GitHub (with a checksum
check), puts the 32-bit `d3d9.dll` next to `HLA.exe` and creates `dxvk.conf`:

```
dxvk.numCompilerThreads = 1
```

Without this line the game may close at the start of a fight on NVIDIA
graphics cards: the driver's shader compiler (`nvgpucomp32.dll`) does not fit
into the 32-bit process memory when it compiles shaders in several threads.

Also recommended:

- Steam → Settings → Downloads → turn off "Enable Shader Pre-caching".
  Otherwise the launcher shows a window with `Fossilize` messages after the
  game exits, and the Steam layer takes up memory inside the game process.
- Turn off the Steam overlay for this game and do not run RivaTuner (RTSS)
  with it: these are also layers that live in the game's memory.

To check that DXVK works: `HLA_d3d9.log` appears next to `HLA.exe` and
contains the lines `Found config file: dxvk.conf` and
`dxvk.numCompilerThreads = 1`.

## Shop cache

The game renders the item icons itself and stores them in
`RenderedItems\<resolution>.zip`. After optimizing, open the shop with the
`shop` console command: the cache gets built, and shops open instantly after
that. If the game still crashes, just repeat it: finished icons are kept.
Archives for other screen resolutions can be deleted.

Do not rebuild or edit these zip files with other tools: the game checks them
for the `ver_1.0` archive comment and starts the cache from scratch if it is
missing.

## Building from source

Python 3.10+ is required:

```
pip install -r requirements.txt
python texopt.py --help
pip install pyinstaller
pyinstaller --onefile --name texopt texopt.py
```

GitHub Actions builds `texopt.exe` when a `v*` tag is pushed and attaches it
to the release.

## License

MIT, see `LICENSE`. DXVK is distributed under the zlib/libpng license and is
downloaded from its official releases page.