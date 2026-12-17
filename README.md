# East Coast Rationalist Megameetup 2026 name badges

Builds the badge print files for the Canon CX-G6400 plastic-card printer, following
its "Designing for the Badge Printer" guide (Rev. Dec 2026).

## Running it

You need [uv](https://docs.astral.sh/uv/). From this folder:

```
uv run build.py
```

uv reads the dependencies from the top of `build.py` and installs them the first
time. The script takes no arguments; everything it reads is in this folder, and it
writes these files into `out/`:

| File | What it is |
|---|---|
| `Megameetup2026-badges-01.pdf`, `-02.pdf`, … | The badges, 25 per file, one 3.5 × 5.5 in card per page |
| `Megameetup2026-badges-01-preview.png`, … | Each file's cards side by side, for checking the layout |
| `Megameetup2026-color-proof.pdf` | One card to print first (see [Colour](#colour)) |

The backs repeat the front design, so each badges file is used for both sides of
its cards. Each run clears out the badges files and previews from the run before,
so `out/` never holds a stale batch. At the end the script checks each PDF against
the guide's "before you send" list (card-size pages, sRGB only, fonts embedded, no
bleed or marks, text 6 pt or larger) and stops with an error if anything fails.

The preview's colours are approximate, so use it to check layout, not colour.

## What's in the folder

| Path | |
|---|---|
| `build.py` | The build script |
| `NameBadgesBGr1.pdf` | The original badge design (input) |
| `fonts/` | URW Gothic Demi and Book, open-licensed stand-ins for Century Gothic, with their licence files |
| `icons/megameetup_full.svg` | Full-colour crowd |
| `icons/megameetup_saturday.svg` | Crowd for Saturday |
| `icons/megameetup_sunday.svg` | Crowd for Sunday |
| `icons/solstice.svg` | Solstice disc (`day-and-night-edit1`) |
| `icons/FOGRA39L_coated.icc` | Colour profile used to convert the original CMYK art to sRGB |

## What the guide asks for, and how the build does it

| Guide | Build |
|---|---|
| One PDF per side | The backs repeat the front design, so the same file serves as both the fronts file and the backs file |
| 3.5 × 5.5 in pages | One card per page, no bleed, no crop marks |
| sRGB, fonts embedded | The original CMYK artwork is converted to sRGB; all fonts are embedded subsets |
| White rim | Art stops on a rounded edge 2.5 mm in, with 2.5 mm corners |
| Notch at the slot | 22.2 × 9.6 mm notch with 3.9 mm inner corners, so one file works on punched and unpunched cards |
| Text safe area | All text is 4 mm in and below the top 12 mm; `build.py` refuses to place text outside it |
| Printer offset | Everything is nudged 0.25 mm left (`NUDGE_X`), since the printer lands art 0.25 mm right of centre |
| Shared background | The artwork is one 300 ppi image shared by every card; title, names and icons are live vector art on top |

At the printer, don't use the driver's "w/hole" size: it blanks the top 11 mm.

## Colour

The guide warns that the printer prints dark areas lighter than the screen, and
that deep navy came out royal blue with a purple cast at Takeoff. `build.py` has
five correction levels (0 = as on screen, 4 = strongest). Each one darkens dark
colours a little more and turns blues away from purple.

1. Print `out/Megameetup2026-color-proof.pdf` on the badge stock.
2. Pick the row that looks most like the screen.
3. Set `PRINT_LEVEL` near the top of `build.py` to that number (it's 2 now) and
   run the build again.

## Changing things

Settings are near the top of `build.py`:

| Setting | |
|---|---|
| `PRINT_LEVEL` | Colour correction level, 0–4 (see [Colour](#colour)) |
| `NUDGE_X` | Sideways shift for the printer's offset (−0.25 mm) |
| `ICON_Y` | Vertical centre of both icons, in points from the bottom |
| `MEGA_X`, `MEGA_W` | Centre and width of the Megameetup icon (bottom-left) |
| `SOL_X`, `SOL_W` | Centre and width of the Solstice icon (bottom-right) |
| `ICON_HALO` | Width of the white keyline around the icons (3.2 pt) |
| `NAME_MAXSIZE` | Largest size for the attendee name; long names shrink to fit |
| `VARIANTS` | One line per card: `(Megameetup icon, Solstice?, name, title)` |
| `BADGES_PER_FILE` | How many cards go in each badges PDF (25) |

In `VARIANTS`, the Megameetup icon is `'full'`, `'saturday'`, `'sunday'` or `None`.
Add a line per attendee to print named badges, for example:

```python
('saturday', True, 'Jane Doe', None),
```

To use a different icon, replace the SVG in `icons/` with one of the same name. The
script expects flat-colour artwork (fills, strokes and plain rectangles, no
gradients or embedded images) on a square viewBox, like the ones supplied.

Measurements in `build.py` are in points (72 per inch) unless marked as mm.

## Licences

The fonts in `fonts/` are from URW's base35 set, distributed by Artifex under the
AGPL v3 with a font-embedding exception; see the licence files there. The colour
profile in `icons/` comes from TeX Live's `colorprofiles` package and is marked as
free of known copyright restrictions.
