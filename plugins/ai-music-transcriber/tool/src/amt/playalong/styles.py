"""MuseScore style files (.mss) used by the engraver and for the printable PDF.
The texts reproduce the original engraving pipeline byte for byte, so earlier engravings can be
regenerated losslessly; only the chord spelling is a parameter.
"""
SPATIUM_MM = 1.75   # staff space the engraver assumes (MusicXML scaling 7 mm / 40 tenths)
UNITS_PER_IN = 1200  # MuseScore SVG units
MARGIN_IN = 0.2

# MuseScore's chordSymbolSpelling values (src/engraving/types/typesconv.cpp)
SPELLINGS = {"standard": "standard", "german": "german", "german_pure": "germanPure"}


def dpi_for(space_px):
    """Whole-number dpi for a staff space in px: MuseScore sizes a PNG page with the exact dpi
    but draws the music at the integer one, so a fractional dpi makes bar geometry drift."""
    return round(space_px / (SPATIUM_MM / 25.4))


def layout_style(view_w, dpi, band_sp, tight_gap, spelling="german", page_h_in=80):
    """Pass 1: the whole score on one tall page, systems exactly one view wide."""
    page_w_in = view_w / dpi + 2 * MARGIN_IN
    gap = (band_sp - 4 + 2) if tight_gap is None else tight_gap
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<museScore version="4.70"><Style>
<pageWidth>{page_w_in:.4f}</pageWidth><pageHeight>{page_h_in}</pageHeight>
<pagePrintableWidth>{page_w_in - 2 * MARGIN_IN:.4f}</pagePrintableWidth>
<pageEvenLeftMargin>{MARGIN_IN}</pageEvenLeftMargin><pageOddLeftMargin>{MARGIN_IN}</pageOddLeftMargin>
<pageEvenTopMargin>{MARGIN_IN}</pageEvenTopMargin><pageOddTopMargin>{MARGIN_IN}</pageOddTopMargin>
<pageEvenBottomMargin>{MARGIN_IN}</pageEvenBottomMargin><pageOddBottomMargin>{MARGIN_IN}</pageOddBottomMargin>
<showHeader>0</showHeader><showFooter>0</showFooter>
<showMeasureNumberOne>1</showMeasureNumberOne>
<measureNumberInterval>1</measureNumberInterval><measureNumberSystem>0</measureNumberSystem>
<hideInstrumentNameIfOneInstrument>1</hideInstrumentNameIfOneInstrument>
<firstSystemInstNameVisibility>2</firstSystemInstNameVisibility><subsSystemInstNameVisibility>2</subsSystemInstNameVisibility>
<enableVerticalSpread>0</enableVerticalSpread>
<minSystemDistance>{gap:.1f}</minSystemDistance><maxSystemDistance>{gap:.1f}</maxSystemDistance>
<chordSymbolSpelling>{SPELLINGS[spelling]}</chordSymbolSpelling>
<ottavaNumbersOnly>0</ottavaNumbersOnly>
<ottava8VBText>&lt;sym&gt;ottavaBassaVb&lt;/sym&gt;</ottava8VBText>
<ottava8VBContinueText>(&lt;sym&gt;ottavaBassaVb&lt;/sym&gt;)</ottava8VBContinueText>
</Style></museScore>
"""


def line_style(view_w, dpi, density, spelling="german"):
    """Pass 2: one line of bars engraved alone, justified to the full view width."""
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<museScore version="4.70"><Style>
<pageWidth>{view_w / dpi + 2 * MARGIN_IN:.4f}</pageWidth><pageHeight>4</pageHeight>
<pagePrintableWidth>{view_w / dpi:.4f}</pagePrintableWidth>
<pageEvenLeftMargin>{MARGIN_IN}</pageEvenLeftMargin><pageOddLeftMargin>{MARGIN_IN}</pageOddLeftMargin>
<pageEvenTopMargin>0.6</pageEvenTopMargin><pageOddTopMargin>0.6</pageOddTopMargin>
<showHeader>0</showHeader><showFooter>0</showFooter><lastSystemFillLimit>0</lastSystemFillLimit>
<showMeasureNumberOne>1</showMeasureNumberOne><measureNumberInterval>1</measureNumberInterval>
<measureNumberSystem>0</measureNumberSystem>
<hideInstrumentNameIfOneInstrument>1</hideInstrumentNameIfOneInstrument>
<firstSystemInstNameVisibility>2</firstSystemInstNameVisibility><subsSystemInstNameVisibility>2</subsSystemInstNameVisibility>
<spacingDensity>{density}</spacingDensity>
<chordSymbolSpelling>{SPELLINGS[spelling]}</chordSymbolSpelling><ottavaNumbersOnly>0</ottavaNumbersOnly>
<ottava8VBText>&lt;sym&gt;ottavaBassaVb&lt;/sym&gt;</ottava8VBText>
<ottava8VBContinueText>(&lt;sym&gt;ottavaBassaVb&lt;/sym&gt;)</ottava8VBContinueText>
</Style></museScore>
"""


def print_style(spelling="german"):
    """A4 printable score (the original score_style.mss)."""
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<museScore version="4.70"><Style>
<pageWidth>8.27</pageWidth><pageHeight>11.69</pageHeight><pagePrintableWidth>7.47</pagePrintableWidth>
<pageEvenLeftMargin>0.4</pageEvenLeftMargin><pageOddLeftMargin>0.4</pageOddLeftMargin>
<pageEvenTopMargin>0.4</pageEvenTopMargin><pageOddTopMargin>0.4</pageOddTopMargin>
<pageEvenBottomMargin>0.5</pageEvenBottomMargin><pageOddBottomMargin>0.5</pageOddBottomMargin>
<spatium>1.85</spatium>
<chordSymbolSpelling>{SPELLINGS[spelling]}</chordSymbolSpelling>
<ottavaNumbersOnly>0</ottavaNumbersOnly>
<ottava8VBText>&lt;sym&gt;ottavaBassaVb&lt;/sym&gt;</ottava8VBText>
<ottava8VBContinueText>(&lt;sym&gt;ottavaBassaVb&lt;/sym&gt;)</ottava8VBContinueText>
<showMeasureNumberOne>1</showMeasureNumberOne>
<measureNumberInterval>1</measureNumberInterval><measureNumberSystem>0</measureNumberSystem>
<hideInstrumentNameIfOneInstrument>1</hideInstrumentNameIfOneInstrument>
<firstSystemInstNameVisibility>2</firstSystemInstNameVisibility><subsSystemInstNameVisibility>2</subsSystemInstNameVisibility>
</Style></museScore>
"""
