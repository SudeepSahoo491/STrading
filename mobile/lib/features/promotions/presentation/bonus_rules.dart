/// The bonus rule book (owner D-124): opened from the "You have claimed …" message in the
/// Message Box, as a centred pop-up with a close button at the top right.
///
/// OWNER: replace the rules below with the final wording. They are placeholders written by
/// the developer; nothing else in the app reads them. Keep each rule one short paragraph.
library;

import 'package:flutter/material.dart';
import 'package:material_symbols_icons/symbols.dart';

import '../../../design/design.dart';

abstract final class BonusRules {
  static const String title = 'Bonus rule book';

  // ---- OWNER: edit the rules here -------------------------------------------------------
  static const List<String> rules = [
    'Your bonus raises the price you can set when you list a product for sale on STrading.',
    'The bonus is not cash. It cannot be withdrawn, transferred to another account or used to pay for a purchase.',
    'Each account receives the welcome bonus once. The amount is decided by STrading when the bonus is given to you.',
    'While your account is restricted, the bonus is locked. It becomes usable again when the restriction ends.',
    'You can use the bonus only for products you are allowed to sell under the marketplace rules.',
    'STrading may update these rules. The rules shown here always apply.',
  ];
  // ---------------------------------------------------------------------------------------
}

/// Opens the rule book in the middle of the screen; the X at the top right closes it.
Future<void> showBonusRules(BuildContext context) =>
    showDialog<void>(context: context, barrierDismissible: true, builder: (context) => const BonusRulesDialog());

class BonusRulesDialog extends StatelessWidget {
  const BonusRulesDialog({super.key});

  @override
  Widget build(BuildContext context) {
    final colors = AppColors.of(context);
    return Dialog(
      backgroundColor: colors.surface,
      insetPadding: const EdgeInsets.symmetric(horizontal: Space.s5, vertical: Space.s8),
      shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(Radii.lg)),
      child: ConstrainedBox(
        constraints: const BoxConstraints(maxWidth: 420, maxHeight: 560),
        child: Column(
          mainAxisSize: MainAxisSize.min,
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            Padding(
              padding: const EdgeInsets.fromLTRB(Space.s5, Space.s3, Space.s2, 0),
              child: Row(
                children: [
                  Icon(Symbols.menu_book_rounded, color: colors.primary, size: Sizes.iconSm),
                  const SizedBox(width: Space.s2),
                  Expanded(
                    child: Semantics(
                      header: true,
                      child: Text(BonusRules.title, style: AppType.titleM.copyWith(color: colors.textPrimary)),
                    ),
                  ),
                  SizedBox.square(
                    dimension: Sizes.touch,
                    child: IconButton(
                      tooltip: 'Close',
                      onPressed: () => Navigator.of(context).pop(),
                      icon: Icon(Symbols.close_rounded, color: colors.textSecondary),
                    ),
                  ),
                ],
              ),
            ),
            const Divider(height: Space.s4),
            Flexible(
              child: SingleChildScrollView(
                padding: const EdgeInsets.fromLTRB(Space.s5, 0, Space.s5, Space.s5),
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    for (var i = 0; i < BonusRules.rules.length; i++)
                      Padding(
                        padding: const EdgeInsets.only(bottom: Space.s3),
                        child: Row(
                          crossAxisAlignment: CrossAxisAlignment.start,
                          children: [
                            Container(
                              width: 24,
                              height: 24,
                              alignment: Alignment.center,
                              decoration: BoxDecoration(color: colors.primaryContainer, shape: BoxShape.circle),
                              child: Text('${i + 1}', style: AppType.labelM.copyWith(color: colors.primary)),
                            ),
                            const SizedBox(width: Space.s3),
                            Expanded(
                              child: Text(
                                BonusRules.rules[i],
                                style: AppType.bodyM.copyWith(color: colors.textPrimary),
                              ),
                            ),
                          ],
                        ),
                      ),
                  ],
                ),
              ),
            ),
          ],
        ),
      ),
    );
  }
}
