/// Content components for HOME and BUY (design system §10.2, §10.3, §10.4, §17):
/// the product-type tile, the media row card, the definition list, star ratings and
/// review items, radio rows and the active-order strip. They present server values
/// only; no business rule lives here.
library;

import 'package:flutter/material.dart';
import 'package:material_symbols_icons/symbols.dart';

import '../clay/clay_surface.dart';
import '../tokens/colors.dart';
import '../tokens/depth.dart';
import '../tokens/spacing.dart';
import '../tokens/typography.dart';
import '../value/value_amounts.dart';
import 'buttons.dart';

/// Above this text scale, two-column rows stack (design system §13: rows stack and
/// amounts move under labels at large text sizes).
const double kStackTextScale = 1.3;

bool stacksAtTextScale(BuildContext context) => MediaQuery.textScalerOf(context).scale(10) / 10 > kStackTextScale;

/// The flat product-type tile shown where a product has no preview.
class StProductTypeTile extends StatelessWidget {
  const StProductTypeTile({required this.icon, this.iconSize = 32, super.key});

  final IconData icon;
  final double iconSize;

  @override
  Widget build(BuildContext context) {
    final colors = AppColors.of(context);
    return ExcludeSemantics(
      child: ColoredBox(
        color: colors.surfaceInset,
        child: Center(
          child: Icon(icon, size: iconSize, color: colors.textSecondary),
        ),
      ),
    );
  }
}

/// A flat licence indicator pill ("Transferable", or the server's licence name).
class StLicencePill extends StatelessWidget {
  const StLicencePill({required this.label, required this.icon, super.key});

  final String label;
  final IconData icon;

  @override
  Widget build(BuildContext context) {
    final colors = AppColors.of(context);
    final neutral = colors.status(StatusFamily.neutral);
    return Container(
      constraints: const BoxConstraints(minHeight: Sizes.pill),
      padding: const EdgeInsets.only(left: Space.s2, right: 10),
      decoration: BoxDecoration(color: neutral.container, borderRadius: Radii.pill),
      child: Row(
        mainAxisSize: MainAxisSize.min,
        children: [
          Icon(icon, size: Sizes.iconXs, color: neutral.foreground),
          const SizedBox(width: Space.s1),
          Flexible(
            child: Text(label, style: AppType.labelM.copyWith(color: neutral.onContainer)),
          ),
        ],
      ),
    );
  }
}

/// The BUY discovery card (screen spec §4.1): an 88 dp preview, the title, the product
/// type, the licence indicator, the price (money) and the Purchase Reward as a credit
/// chip, and a flat tonal "Buy" button. No seller name (§42). The card opens the
/// product detail; "Buy" is a separate focus target.
class StMediaRowCard extends StatelessWidget {
  const StMediaRowCard({
    required this.preview,
    required this.title,
    required this.typeLabel,
    required this.licenceLabel,
    required this.licenceIcon,
    required this.price,
    required this.rewardText,
    required this.onOpen,
    required this.onBuy,
    super.key,
  });

  /// The preview image, or the product-type tile.
  final Widget preview;
  final String title;
  final String typeLabel;
  final String licenceLabel;
  final IconData licenceIcon;

  /// Server display strings.
  final String price;
  final String rewardText;
  final VoidCallback onOpen;

  /// Null disables "Buy" (the screen explains why).
  final VoidCallback? onBuy;

  @override
  Widget build(BuildContext context) {
    final colors = AppColors.of(context);
    final info = Row(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        ClipRRect(
          borderRadius: BorderRadius.circular(Radii.sm),
          child: SizedBox.square(dimension: 88, child: preview),
        ),
        const SizedBox(width: Space.s3),
        Expanded(
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Text(
                title,
                maxLines: 2,
                overflow: TextOverflow.ellipsis,
                style: AppType.titleS.copyWith(color: colors.textPrimary),
              ),
              const SizedBox(height: 2),
              Text(typeLabel, style: AppType.caption.copyWith(color: colors.textTertiary)),
              const SizedBox(height: Space.s2),
              StLicencePill(label: licenceLabel, icon: licenceIcon),
              const SizedBox(height: Space.s2),
              Wrap(
                spacing: Space.s2,
                runSpacing: Space.s2,
                crossAxisAlignment: WrapCrossAlignment.center,
                children: [
                  MoneyAmount(display: price),
                  StCreditChip(text: rewardText),
                ],
              ),
            ],
          ),
        ),
      ],
    );
    // Two focus targets: the product (opens the detail) and "Buy".
    return ClaySurface(
      level: ClayLevel.subtle,
      borderRadius: Radii.card,
      padding: const EdgeInsets.all(Space.s3),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          Semantics(
            container: true,
            button: true,
            label: '$title, $typeLabel, $licenceLabel, price $price, Purchase Reward $rewardText, platform credit',
            onTap: onOpen,
            excludeSemantics: true,
            child: Material(
              type: MaterialType.transparency,
              child: InkWell(
                onTap: onOpen,
                borderRadius: BorderRadius.circular(Radii.md),
                splashFactory: NoSplash.splashFactory,
                child: info,
              ),
            ),
          ),
          const SizedBox(height: Space.s2),
          Align(
            alignment: Alignment.centerRight,
            child: StButton.tonal(label: 'Buy', semanticLabel: 'Buy $title', flat: true, onPressed: onBuy),
          ),
        ],
      ),
    );
  }
}

/// Label–value pairs (licence, file information). Stacks under large text.
class StDefinitionList extends StatelessWidget {
  const StDefinitionList({required this.entries, super.key});

  final List<(String, String)> entries;

  @override
  Widget build(BuildContext context) {
    final colors = AppColors.of(context);
    final stack = stacksAtTextScale(context);
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        for (var i = 0; i < entries.length; i++) ...[
          if (i > 0) const Divider(),
          MergeSemantics(
            child: Padding(
              padding: const EdgeInsets.symmetric(vertical: 10),
              child: Flex(
                direction: stack ? Axis.vertical : Axis.horizontal,
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  _maybeExpanded(
                    stack,
                    2,
                    Text(entries[i].$1, style: AppType.labelM.copyWith(color: colors.textSecondary)),
                  ),
                  if (!stack) const SizedBox(width: Space.s3),
                  _maybeExpanded(
                    stack,
                    3,
                    Text(entries[i].$2, style: AppType.bodyM.copyWith(color: colors.textPrimary)),
                  ),
                ],
              ),
            ),
          ),
        ],
      ],
    );
  }

  static Widget _maybeExpanded(bool stack, int flex, Widget child) =>
      stack ? child : Expanded(flex: flex, child: child);
}

/// Five stars for a server rating (1–5). Read as "Rated 4 out of 5".
class StStarRating extends StatelessWidget {
  const StStarRating({required this.rating, this.size = Sizes.iconXs, super.key});

  final int rating;
  final double size;

  @override
  Widget build(BuildContext context) {
    final colors = AppColors.of(context);
    return Semantics(
      label: 'Rated $rating out of 5',
      excludeSemantics: true,
      child: Row(
        mainAxisSize: MainAxisSize.min,
        children: [
          for (var i = 1; i <= 5; i++)
            Icon(Symbols.star_rounded, size: size, fill: i <= rating ? 1 : 0, color: colors.textPrimary),
        ],
      ),
    );
  }
}

/// One review (screen spec §4.3): stars, the server's masked name, the date and text.
class StReviewItem extends StatelessWidget {
  const StReviewItem({required this.rating, required this.reviewer, required this.date, this.text, super.key});

  final int rating;

  /// Masked by the server ("su***p").
  final String reviewer;
  final String date;
  final String? text;

  @override
  Widget build(BuildContext context) {
    final colors = AppColors.of(context);
    return MergeSemantics(
      child: Padding(
        padding: const EdgeInsets.symmetric(vertical: Space.s3),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Wrap(
              spacing: Space.s2,
              runSpacing: Space.s1,
              crossAxisAlignment: WrapCrossAlignment.center,
              children: [
                StStarRating(rating: rating),
                Text(reviewer, style: AppType.labelM.copyWith(color: colors.textPrimary)),
                Text(date, style: AppType.caption.copyWith(color: colors.textTertiary)),
              ],
            ),
            if (text != null && text!.isNotEmpty) ...[
              const SizedBox(height: Space.s1),
              Text(text!, style: AppType.bodyM.copyWith(color: colors.textPrimary)),
            ],
          ],
        ),
      ),
    );
  }
}

/// A radio row: the whole row is the 48 dp target; a 22 dp outlined circle that fills
/// Cyprus with a Sand check when selected (design system §10.4).
class StRadioRow extends StatelessWidget {
  const StRadioRow({required this.label, required this.selected, required this.onTap, super.key});

  final String label;
  final bool selected;
  final VoidCallback? onTap;

  @override
  Widget build(BuildContext context) {
    final colors = AppColors.of(context);
    return Semantics(
      container: true,
      inMutuallyExclusiveGroup: true,
      checked: selected,
      enabled: onTap != null,
      label: label,
      onTap: onTap,
      excludeSemantics: true,
      child: Material(
        type: MaterialType.transparency,
        child: InkWell(
          onTap: onTap,
          splashFactory: NoSplash.splashFactory,
          child: ConstrainedBox(
            constraints: const BoxConstraints(minHeight: Sizes.touch),
            child: Padding(
              padding: const EdgeInsets.symmetric(vertical: Space.s2),
              child: Row(
                children: [
                  Container(
                    width: 22,
                    height: 22,
                    decoration: BoxDecoration(
                      shape: BoxShape.circle,
                      color: selected ? colors.primary : Colors.transparent,
                      border: Border.all(color: selected ? colors.primary : colors.borderStrong, width: 1.5),
                    ),
                    child: selected ? Icon(Symbols.check_rounded, size: 14, color: colors.onPrimary) : null,
                  ),
                  const SizedBox(width: Space.s3),
                  Expanded(
                    child: Text(label, style: AppType.bodyL.copyWith(color: colors.textPrimary)),
                  ),
                ],
              ),
            ),
          ),
        ),
      ),
    );
  }
}

/// The active-order strip (C-12; screen spec §2.1): a compact L1 row under the top bar
/// on HOME and BUY while one of the user's orders needs their action, with the order
/// title, the next action in words and a chevron. It is fed only by the backend's
/// `next_action`; nothing here decides whether an order needs action.
class StActiveOrderStrip extends StatelessWidget {
  const StActiveOrderStrip({required this.title, required this.action, required this.onTap, this.amount, super.key});

  final String title;

  /// The next action in words, from the server's `next_action`.
  final String action;

  /// The order amount as the server displays it.
  final String? amount;
  final VoidCallback onTap;

  @override
  Widget build(BuildContext context) {
    final colors = AppColors.of(context);
    final info = colors.status(StatusFamily.info);
    return Semantics(
      container: true,
      button: true,
      label: amount == null ? '$title, $action' : '$title, $amount, $action',
      onTap: onTap,
      excludeSemantics: true,
      child: Material(
        type: MaterialType.transparency,
        child: InkWell(
          onTap: onTap,
          borderRadius: Radii.input,
          splashFactory: NoSplash.splashFactory,
          child: ClaySurface(
            level: ClayLevel.subtle,
            borderRadius: Radii.input,
            padding: const EdgeInsets.symmetric(horizontal: 14, vertical: 10),
            child: ConstrainedBox(
              constraints: const BoxConstraints(minHeight: Sizes.touch - 20),
              child: Row(
                children: [
                  Icon(Symbols.pending_actions_rounded, size: Sizes.iconSm, color: info.foreground),
                  const SizedBox(width: 10),
                  Expanded(
                    child: Column(
                      crossAxisAlignment: CrossAxisAlignment.start,
                      mainAxisSize: MainAxisSize.min,
                      children: [
                        Text(
                          title,
                          maxLines: 1,
                          overflow: TextOverflow.ellipsis,
                          style: AppType.titleS.copyWith(color: colors.textPrimary),
                        ),
                        Text(action, style: AppType.bodyS.copyWith(color: colors.textSecondary)),
                      ],
                    ),
                  ),
                  if (amount != null) ...[
                    const SizedBox(width: 10),
                    Text(amount!, style: AppType.titleS.copyWith(color: colors.textPrimary)),
                  ],
                  const SizedBox(width: 4),
                  Icon(Symbols.chevron_right_rounded, color: colors.primary),
                ],
              ),
            ),
          ),
        ),
      ),
    );
  }
}
