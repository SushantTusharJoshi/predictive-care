# Handwriting fonts (data only)

17 handwriting fonts from [google/fonts](https://github.com/google/fonts) at the commit in `SOURCE.txt`, used by
`render.font_text` to draw handwritten values. 15 are under the SIL Open Font License 1.1 (`OFL-sample.txt` is that
licence text with Caveat's copyright line; each font's own copyright line is in its file's name table) and 2
(HomemadeApple, JustAnotherHand) under the Apache License 2.0 (`APACHE-LICENSE-2.0.txt`). Both licences allow
redistribution with the licence kept beside the files; the fonts are not modified or sold.

`split.json` fixes which fonts may be trained on: 9 TRAIN fonts for training data; 3 VAL fonts (IndieFlower, a
casual print; LaBelleAurore, a cursive; NothingYouCouldDo, a scrawl), held out of training, that draw the external
set's validation twin (`external_val.py`) where the layout path's calibration and floors are fitted; and 5 TEST
fonts (Kalam, JustAnotherHand, Cedarville-Cursive, HomemadeApple, ReenieBeanie) used only to render the held-out
external set (`render_external.py`). `train_reader.layout_training_labels` refuses to run if a TEST or VAL font
reaches its labels. Every handwriting font is laid out with Pillow's BASIC engine (`render._ttf`), so the images do
not depend on whether raqm is installed.
