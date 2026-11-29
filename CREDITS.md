# Credits and third-party licenses

OpenHoop is free software released under the **GNU General Public License v3.0** (see `LICENSE`).

## Included in this repository

| What | Where | License |
|---|---|---|
| Thread colour palettes (75 brands) | `01_riferimenti/palette_inkstitch/` | From [Ink/Stitch](https://github.com/inkstitch/inkstitch), GPL-3.0 |
| OpenHoop logo | `02_script/brand/` | Part of OpenHoop, GPL-3.0 |

## Downloaded by the installer or at first use (not included)

| What | Used for | License |
|---|---|---|
| [Ink/Stitch embroidery fonts](https://github.com/inkstitch/embroidery-fonts) | Lettering | Each font has its own `LICENSE` file (mostly OFL / GPL) |
| [SigLIP 2](https://huggingface.co/google/siglip2-so400m-patch16-384) (Google) | Search by meaning, similar designs | Apache-2.0 |
| [OPUS-MT](https://huggingface.co/Helsinki-NLP) it/fr/es → en (University of Helsinki) | Translating searches for free designs | CC-BY-4.0 |

## Python libraries

[pyembroidery](https://github.com/EmbroidePy/pyembroidery) (MIT), [Shapely](https://github.com/shapely/shapely) (BSD),
NumPy, SciPy, scikit-image (BSD), Pillow (HPND), [svgelements](https://github.com/meerk40t/svgelements) (MIT),
PyTorch (BSD), Hugging Face Transformers / Hub, safetensors (Apache-2.0), sentencepiece (Apache-2.0), [segno](https://github.com/heuer/segno) (BSD, QR code for the phone).

Android app (`android/`): [ZXing Android Embedded](https://github.com/journeyapps/zxing-android-embedded) and
[ZXing](https://github.com/zxing/zxing) (Apache-2.0, QR code scanner), AndroidX Activity/Core (Apache-2.0).

## Online sources for «Find free designs»

Search results come from [Iconify](https://iconify.design/), [SVG Repo](https://www.svgrepo.com/), [Openclipart](https://openclipart.org/),
[Wikimedia Commons](https://commons.wikimedia.org/), [Pixabay](https://pixabay.com/) (with your own free API key) and, for the
«characters» option, fan wikis and Safebooru. Each image keeps its own license, shown in the app next to the result.

**Characters from cartoons and video games are protected by copyright and trademarks: use them for personal
projects only, never for things you sell.**

## Optional services

- [DeepSeek](https://platform.deepseek.com/) API (your own key) for the digitizer's «AI help».
