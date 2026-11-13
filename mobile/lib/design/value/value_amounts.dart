/// Money, platform credit and selling capacity (design system §4; D-065, D-072,
/// D-084, C-21). The three concepts can never look alike:
///
/// * [MoneyAmount]: neutral Dark Gray, the strongest hierarchy; the extra-large size
///   is only for an amount someone actually pays.
/// * [CreditAmount]: Charcoal Violet, always with the credit glyph and a label, never
///   larger than the large size, never elevated.
/// * [CapacityIndicator]: a flat dashed boundary with the ceiling glyph and the exact
///   wording "Remaining selling capacity"; never filled, never tactile.
/// * [SignedAmount]: Balance Record amounts in neutral ink with their sign; never
///   green or red.
///
/// Every amount is a backend display string; the app never formats or computes money.
library;

import 'package:flutter/material.dart';
import 'package:material_symbols_icons/symbols.dart';

import '../clay/clay_surface.dart';
import '../components/glyphs.dart';
import '../tokens/colors.dart';
import '../tokens/depth.dart';
import '../tokens/spacing.dart';
import '../tokens/typography.dart';

/// The exact UI wording for capacity (UI_SPEC §9, D-084).
const String kRemainingSellingCapacity = 'Remaining selling capacity';

/// UI_SPEC §7: the price-step wording; [CapacityIndicator.maximumPrice] adds the amount.
const String kMaximumPriceYouCanSet = 'Maximum price you can set';

enum AmountSize { xl, l, m, s }

TextStyle _amountStyle(AmountSize size) => switch (size) {
  AmountSize.xl => AppType.amountXL,
  AmountSize.l => AppType.amountL,
  AmountSize.m => AppType.amountM,
  AmountSize.s => AppType.amountS,
};

class MoneyAmount extends StatelessWidget {
  const MoneyAmount({required this.display, this.size = AmountSize.m, this.label, this.payable = false, super.key})
    : assert(size != AmountSize.xl || payable, 'The extra-large amount is reserved for the amount to pay.');

  /// The server's display string, for example "₹2,129".
  final String display;
  final AmountSize size;

  /// The context label ("Pay exactly", "Price", "Order amount").
  final String? label;

  /// True only for the amount the user actually pays outside the app.
  final bool payable;

  @override
  Widget build(BuildContext context) {
    final colors = AppColors.of(context);
    final amount = Text(display, style: _amountStyle(size).copyWith(color: colors.money), softWrap: false);
    return Semantics(
      label: label == null ? display : '$label, $display',
      excludeSemantics: true,
      child: label == null
          ? amount
          : Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              mainAxisSize: MainAxisSize.min,
              children: [
                Text(label!, style: AppType.labelM.copyWith(color: colors.textSecondary)),
                amount,
              ],
            ),
    );
  }
}

class CreditAmount extends StatelessWidget {
  const CreditAmount({
    required this.display,
    required this.label,
    this.size = AmountSize.m,
    this.pending = false,
    this.pendingText = 'Pending',
    super.key,
  }) : assert(size != AmountSize.xl, 'Platform credit is never shown at the largest size.'),
       assert(label != '', 'Every credit amount carries a label (C-21).');

  /// The server's display string.
  final String display;

  /// "Purchase Reward", "Referral commission (platform credit)" and so on.
  final String label;
  final AmountSize size;

  /// On an unfinished order the reward is pending (§62): shown with a `schedule` icon
  /// and the word (design system §4 rule 8).
  final bool pending;

  /// "Pending", or "Pending until verified" before an order exists (screen spec §4.5).
  final String pendingText;

  @override
  Widget build(BuildContext context) {
    final colors = AppColors.of(context);
    final spoken = '$label, $display, platform credit${pending ? ', ${pendingText.toLowerCase()}' : ''}';
    return Semantics(
      label: spoken,
      excludeSemantics: true,
      child: Row(
        mainAxisSize: MainAxisSize.min,
        children: [
          Container(
            width: 30,
            height: 30,
            decoration: BoxDecoration(color: colors.creditContainer, borderRadius: BorderRadius.circular(Radii.sm)),
            alignment: Alignment.center,
            child: CreditGlyph(color: colors.credit),
          ),
          const SizedBox(width: Space.s2),
          Flexible(
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              mainAxisSize: MainAxisSize.min,
              children: [
                Text(label, style: AppType.labelM.copyWith(color: colors.textSecondary)),
                Wrap(
                  crossAxisAlignment: WrapCrossAlignment.center,
                  spacing: Space.s2,
                  children: [
                    Text(display, style: _amountStyle(size).copyWith(color: colors.credit), softWrap: false),
                    if (pending)
                      Row(
                        mainAxisSize: MainAxisSize.min,
                        children: [
                          Icon(Symbols.schedule_rounded, size: Sizes.iconXs, color: colors.warningText),
                          const SizedBox(width: Space.s1),
                          Flexible(
                            child: Text(pendingText, style: AppType.labelM.copyWith(color: colors.warningText)),
                          ),
                        ],
                      ),
                  ],
                ),
              ],
            ),
          ),
        ],
      ),
    );
  }
}

enum CapacityWording { remaining, maximumPrice }

class CapacityIndicator extends StatelessWidget {
  const CapacityIndicator({required this.display, this.wording = CapacityWording.remaining, this.note, super.key});

  /// The server's display string.
  final String display;
  final CapacityWording wording;

  /// For example "Not cash, cannot be withdrawn."
  final String? note;

  String get text => switch (wording) {
    CapacityWording.remaining => '$kRemainingSellingCapacity: $display',
    CapacityWording.maximumPrice => '$kMaximumPriceYouCanSet: $display',
  };

  @override
  Widget build(BuildContext context) {
    final colors = AppColors.of(context);
    return Semantics(
      container: true,
      label: note == null ? text : '$text. $note',
      excludeSemantics: true,
      child: CustomPaint(
        painter: _DashedBorderPainter(color: colors.borderStrong, radius: Radii.md),
        child: Padding(
          padding: const EdgeInsets.symmetric(horizontal: 14, vertical: Space.s3),
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            mainAxisSize: MainAxisSize.min,
            children: [
              Row(
                children: [
                  CeilingGlyph(color: colors.limitInk),
                  const SizedBox(width: Space.s2),
                  Expanded(
                    child: Text(text, style: AppType.titleS.copyWith(color: colors.limitInk)),
                  ),
                ],
              ),
              if (note != null) ...[
                const SizedBox(height: Space.s1),
                Text(note!, style: AppType.caption.copyWith(color: colors.textTertiary)),
              ],
            ],
          ),
        ),
      ),
    );
  }
}

class _DashedBorderPainter extends CustomPainter {
  _DashedBorderPainter({required this.color, required this.radius});

  final Color color;
  final double radius;

  @override
  void paint(Canvas canvas, Size size) {
    final paint = Paint()
      ..color = color
      ..style = PaintingStyle.stroke
      ..strokeWidth = 1.5;
    final path = Path()..addRRect(RRect.fromRectAndRadius(Offset.zero & size, Radius.circular(radius)));
    for (final metric in path.computeMetrics()) {
      var distance = 0.0;
      while (distance < metric.length) {
        canvas.drawPath(metric.extractPath(distance, distance + 5), paint);
        distance += 9;
      }
    }
  }

  @override
  bool shouldRepaint(_DashedBorderPainter oldDelegate) => oldDelegate.color != color || oldDelegate.radius != radius;
}

/// A Balance Record amount: neutral ink with the server's sign ("+₹500.00",
/// "−₹299.00"). Income and expense are separated by the tab, never by colour.
class SignedAmount extends StatelessWidget {
  const SignedAmount({required this.display, super.key});

  final String display;

  String get spoken {
    if (display.startsWith('+')) return 'plus ${display.substring(1)}';
    if (display.startsWith('-') || display.startsWith('−')) return 'minus ${display.substring(1)}';
    return display;
  }

  @override
  Widget build(BuildContext context) {
    final colors = AppColors.of(context);
    return Semantics(
      label: spoken,
      excludeSemantics: true,
      child: Text(display, style: AppType.amountM.copyWith(color: colors.money), softWrap: false),
    );
  }
}

/// HOME's "Total Purchase Rewards" card (screen spec §3 item 2): an L1 Sand Light card,
/// never elevated, no tint and no gradient; the credit glyph tile, the label, the
/// server's amount in `amount-l` and "Platform credit, not cash" (UI_SPEC §4). It is
/// not a balance card: no chip or card-number motif, no counting-up amount.
class StRewardCard extends StatelessWidget {
  const StRewardCard({required this.display, this.label = 'Total Purchase Rewards', super.key});

  /// The server's display string.
  final String display;
  final String label;

  static const String note = 'Platform credit, not cash';

  @override
  Widget build(BuildContext context) {
    final colors = AppColors.of(context);
    return Semantics(
      container: true,
      label: '$label, $display, platform credit, not cash',
      excludeSemantics: true,
      child: ClaySurface(
        level: ClayLevel.subtle,
        borderRadius: Radii.card,
        padding: const EdgeInsets.all(Space.s5),
        child: Row(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Container(
              width: Sizes.iconTile,
              height: Sizes.iconTile,
              decoration: BoxDecoration(color: colors.creditContainer, borderRadius: BorderRadius.circular(Radii.md)),
              alignment: Alignment.center,
              child: CreditGlyph(color: colors.credit, size: Sizes.iconSm),
            ),
            const SizedBox(width: Space.s3),
            Expanded(
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Text(label, style: AppType.labelM.copyWith(color: colors.textSecondary)),
                  const SizedBox(height: Space.s1),
                  Text(display, style: AppType.amountL.copyWith(color: colors.credit)),
                  const SizedBox(height: Space.s1),
                  Text(note, style: AppType.caption.copyWith(color: colors.textTertiary)),
                ],
              ),
            ),
          ],
        ),
      ),
    );
  }
}

/// A flat credit chip: the credit glyph and the server's reward label, for example
/// "₹136.99 (6.2% + ₹5)" (screen spec §4.1). Never a bare violet number (rule 0).
class StCreditChip extends StatelessWidget {
  const StCreditChip({required this.text, this.label = 'Purchase Reward', super.key});

  /// The server's label.
  final String text;

  /// What the credit is, read by TalkBack before the amount.
  final String label;

  @override
  Widget build(BuildContext context) {
    final colors = AppColors.of(context);
    return Semantics(
      label: '$label, $text, platform credit',
      excludeSemantics: true,
      child: Container(
        constraints: const BoxConstraints(minHeight: Sizes.pill + 4),
        padding: const EdgeInsets.symmetric(horizontal: Space.s2, vertical: 3),
        decoration: BoxDecoration(color: colors.creditContainer, borderRadius: Radii.pill),
        child: Row(
          mainAxisSize: MainAxisSize.min,
          children: [
            CreditGlyph(color: colors.credit, size: Sizes.iconXs),
            const SizedBox(width: Space.s1),
            Flexible(
              child: Text(
                text,
                style: AppType.labelM.copyWith(color: colors.credit, fontWeight: FontWeight.w600),
              ),
            ),
          ],
        ),
      ),
    );
  }
}
