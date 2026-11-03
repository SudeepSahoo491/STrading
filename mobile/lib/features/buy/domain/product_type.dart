/// Display names and icons for the server's product-type codes (`core.products`
/// product types). Only the words and icon are chosen here; an unknown code is shown
/// as "Digital product" with a neutral icon.
library;

import 'package:flutter/widgets.dart';
import 'package:material_symbols_icons/symbols.dart';

class ProductTypeDisplay {
  const ProductTypeDisplay(this.label, this.icon);

  final String label;
  final IconData icon;

  /// Photos use a square preview; everything else 16:10 (screen spec §4.2).
  static bool squarePreview(String code) => code == 'PHOTO';
}

ProductTypeDisplay productTypeDisplay(String code) => switch (code) {
  'PHOTO' => const ProductTypeDisplay('Photo', Symbols.image_rounded),
  'VIDEO' => const ProductTypeDisplay('Video', Symbols.movie_rounded),
  'COURSE' => const ProductTypeDisplay('Course', Symbols.school_rounded),
  'EBOOK' => const ProductTypeDisplay('eBook', Symbols.menu_book_rounded),
  'PDF' => const ProductTypeDisplay('PDF', Symbols.picture_as_pdf_rounded),
  'TEMPLATE' => const ProductTypeDisplay('Template', Symbols.dashboard_customize_rounded),
  'GRAPHIC' => const ProductTypeDisplay('Graphic', Symbols.palette_rounded),
  'AUDIO' => const ProductTypeDisplay('Audio', Symbols.graphic_eq_rounded),
  'MUSIC' => const ProductTypeDisplay('Music', Symbols.music_note_rounded),
  '3D_ASSET' => const ProductTypeDisplay('3D asset', Symbols.view_in_ar_rounded),
  'SOFTWARE' => const ProductTypeDisplay('Software', Symbols.code_rounded),
  'OTHER' => const ProductTypeDisplay('Other', Symbols.category_rounded),
  _ => const ProductTypeDisplay('Digital product', Symbols.draft_rounded),
};
