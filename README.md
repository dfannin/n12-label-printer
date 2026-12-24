# Nada N12 Label Printer CLI

Command-line utility for printing text, electronics component symbols, QR codes, and batch labels to a **Nada N12 Thermal Label Maker** over Bluetooth SPP (RFCOMM) using ESC/POS raster graphics (`GS v 0`).

Configured by default for `14 × 40 mm` labels (`96 × 312 px` printable area at 203 DPI).

## Example Labels

| Label | Description |
| --- | --- |
| ![Resistor label example](images/resistor_label.png) | Resistor symbol + two-zone value & spec (`10 kΩ`, `1% 1/4W 0603`) |
| ![Zener diode label with QR code](images/zener_qr_label.png) | Zener diode symbol + QR code + value & spec (`1N4733A`) |
| ![MOSFET label example](images/mosfet_label.png) | MOSFET symbol + value & spec (`2N7000`, `N-CH 60V  TO-92`) |

### Available Component Symbols

![Component symbols sheet](images/symbols_sheet.png)

## Prerequisites

- Ubuntu 22.04 (or Linux with BlueZ `rfcomm`)
- Python 3.10+
- `direnv` (optional, for auto-activating `.venv` when entering this directory)
- Printer paired via Bluetooth (find its MAC with `bluetoothctl devices`; RFCOMM channel `1`)

## Setup

### 1. Python Virtual Environment

Create and activate the virtual environment, then install dependencies:

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

If you have `direnv` installed, the included `.envrc` will auto-activate `.venv` whenever you `cd` into this folder. Enable it once:

```bash
direnv allow
```

*(If `direnv` isn't hooked into your shell yet, add `eval "$(direnv hook bash)"` to `~/.bashrc` and reload your shell.)*

### 2. Bind the Bluetooth Printer

Bind `/dev/rfcomm0` using the helper script (replace `AA:BB:CC:DD:EE:FF` with your printer's MAC address):

```bash
./n12_connect.sh AA:BB:CC:DD:EE:FF
```

You can also export `N12_MAC` in your shell profile (`export N12_MAC="AA:BB:CC:DD:EE:FF"`) and run `./n12_connect.sh` without arguments.

> **Note:** RFCOMM uses lazy binding. The first print after binding takes ~3–5 seconds to establish the Bluetooth connection while the printer LED blinks.

## Usage

### Single-Line & Multi-Line Text

Use `\n` for explicit line breaks. Long text automatically wraps and shrinks to fit.

```bash
./n12_label_printer.py "Cable 01"
./n12_label_printer.py "Line 1\nLine 2\nLine 3"
```

### Two-Zone Component Labels (Value + Spec)

Use `--subtext` for a smaller secondary line underneath the main value:

```bash
./n12_label_printer.py "10 kΩ" --subtext "1% 1/4W 0603" --symbol resistor
```

### Component Symbols (`--symbol`)

Draw a monochrome vector icon on the left:

```bash
./n12_label_printer.py "1N4733A" --subtext "5.1V 1W" --symbol zener
./n12_label_printer.py "2N7000" --subtext "N-CH 60V" --symbol mosfet
./n12_label_printer.py "M3 × 8" --subtext "SS Socket" --symbol mechanical
```

**Available symbols:**
`resistor`, `capacitor`, `polarized_cap`, `inductor`, `diode`, `zener`, `led`, `transistor`, `mosfet`, `fet`, `rf_transistor`, `ic`, `fuse`, `switch`, `connector`, `device`, `wire`, `mechanical`

### Text + QR Code

```bash
# Single-line text with QR code
./n12_label_printer.py "Sensor 01" --qr "https://example.com/s1"

# Multi-line text with QR code
./n12_label_printer.py "Sensor 01\nLab Bench" --qr "https://example.com/s1"

# Centered QR code only
./n12_label_printer.py --qr "https://example.com/s1"
```

### Label Size Presets (`--label`) & Copies (`--copies`)

```bash
./n12_label_printer.py "10 kΩ" --symbol resistor --label 14x50 --copies 3
```

Available presets (at 203 DPI; printhead max width is `96 px` / `12 mm`):
- `12x40` → `96 × 312 px`
- `14x30` → `96 × 232 px`
- `14x40` → `96 × 312 px` *(default)*
- `14x50` → `96 × 392 px`
- `14x75` → `96 × 592 px`

Use `--width` / `--length` to override the preset.

### Batch Mode (Rich CSV, Simple CSV, TXT, or stdin)

#### Rich CSV Template (with `printed` tracking)

Any headered CSV containing columns from the list below is parsed automatically. All columns are optional — leave `qr` blank to omit a QR code on that row.

| Column | Purpose |
| --- | --- |
| `type` | Component type (also auto-selects a matching symbol if `symbol` is empty) |
| `value` | Primary bold text (e.g., `10 kΩ`, `2N7000`, `M3 × 8`) |
| `spec` | Smaller secondary spec (e.g., `1% 1/4W`) |
| `footprint` | Package/footprint appended to `spec` (e.g., `0603`, `TO-92`) |
| `text` / `label` | Free-form label text (used if `value` is empty) |
| `symbol` | Explicit symbol override (see list above) |
| `qr` | Optional QR data/URL (leave empty for no QR code) |
| `copies` | Number of copies for this row (defaults to `--copies` or `1`) |
| `printed` | Empty = new; non-empty (e.g. `2026-12-23`) = already printed |

Example `parts.csv`:

```csv
type,value,spec,footprint,qr,copies,printed
resistor,10 kΩ,1% 1/4W,0603,,2,
zener,1N4733A,5.1V 1W,DO-41,https://example.com/1n4733a,1,
mosfet,2N7000,N-CH 60V,TO-92,,1,
mechanical,M3 × 8,SS Socket,ISO7380,,3,2026-12-20
```

Print unprinted rows (rows with an empty `printed` column are selected by default) and record today's date as each row finishes:

```bash
./n12_label_printer.py --batch parts.csv --mark-printed
```

To force-reprint every row regardless of the `printed` column, pass `--all`.

#### Simple CSV (no header)

1–2 positional columns: `text` and optional `qr`.

```csv
Sensor 01\nLab Bench,https://example.com/s1
Power Supply,
```

#### Plain Text Format

One label per line. Blank lines and lines starting with `#` are ignored. Separate text and QR data with `||`.

```text
# Workshop labels
Cable 01
Sensor 01\nLab Bench || https://example.com/s1
```

```bash
./n12_label_printer.py --batch labels.txt --delay 2.0
```

#### Stdin

```bash
printf "Label A\nLabel B || https://example.com/b\n" | ./n12_label_printer.py --batch -
```

### Preview & Dry Run

Test layout without sending anything to the printer (`--mark-printed` is ignored during `--dry-run`):

```bash
./n12_label_printer.py "10 kΩ" --subtext "1% 0603" --symbol resistor --dry-run --preview preview.png
```

In batch mode, previews are saved with numbered suffixes (`preview_001.png`, `preview_002.png`, ...).

### Calibration

Print a border rectangle with diagonal crosshairs to verify alignment:

```bash
./n12_label_printer.py --calibrate --label 14x40
```

## CLI Options

| Flag | Default | Description |
| --- | --- | --- |
| `text` | — | Label text (use `\n` for explicit line breaks) |
| `--subtext` | `""` | Smaller secondary line below main text |
| `--symbol` | `None` | Monochrome component symbol on the left |
| `--qr` | `None` | Data or URL to encode as a QR code on the left |
| `--batch` | `None` | Path to a `.csv` or `.txt` batch file, or `-` for stdin |
| `--only-new` | on (default) | Skip CSV rows where `printed` is non-empty |
| `--all` | off | Print all CSV rows, including ones already marked `printed` |
| `--mark-printed` | off | Write today's date into CSV `printed` column after printing |
| `--copies` | `1` | Number of copies per label (or default when CSV `copies` is blank) |
| `--delay` | `3.5` | Seconds to pause between labels |
| `--label` | `14x40` | Label size preset (`12x40`, `14x30`, `14x40`, `14x50`, `14x75`) |
| `--calibrate` | off | Print a border calibration pattern |
| `--port` | `/dev/rfcomm0` | Serial device path |
| `--width` | preset | Override printhead width in px (must be divisible by 8) |
| `--length` | preset | Override label length in px |
| `--font` | auto | Path to a custom `.ttf` font file |
| `--size` | `36` | Starting font size in pt |
| `--spec-size` | `18` | Starting secondary/spec font size in pt |
| `--no-autofit` | off | Disable automatic font shrinking |
| `--feed` | off | Send a trailing newline (`\x0a`) after printing |
| `--preview` | `None` | Save PNG preview (adds `_001`, `_002`, ... in batch mode) |
| `--dry-run` | off | Render/preview without writing to the printer |

## Firmware Notes

- Do not send a trailing `\x0a` unless you want an extra blank label feed (`--feed`).
- The printer firmware automatically strips leading blank rows; printing starts on the first black pixel.

## Disclaimer

This is an **independent, unofficial open-source project**. It is not affiliated with, endorsed by, sponsored by, or officially supported by Nada, NDYIN, Phomemo, or any other label printer manufacturer. All product names, trademarks, and registered trademarks are the property of their respective owners and are used here strictly for identification and compatibility purposes.

## License

MIT — see [LICENSE](LICENSE).
