/// Filter chips and segmented tabs (design system §10.3). The selected control rises
/// to elevated clay and also changes fill, label weight and shows a check, so the
/// state never depends on depth alone.
library;

import 'package:flutter/material.dart';
import 'package:material_symbols_icons/symbols.dart';

import '../clay/clay_surface.dart';
import '../tokens/colors.dart';
import '../tokens/depth.dart';
import '../tokens/spacing.dart';
import '../tokens/typography.dart';

class StFilterChip extends StatelessWidget {
  const StFilterChip({required this.label, required this.selected, required this.onSelected, super.key});

  final String label;
  final bool selected;
  final ValueChanged<bool>? onSelected;

  @override
  Widget build(BuildContext context) {
    final colors = AppColors.of(context);
    final foreground = selected ? colors.onPrimary : colors.textSecondary;
    return Semantics(
      container: true,
      button: true,
      selected: selected,
      enabled: onSelected != null,
      label: label,
      onTap: onSelected == null ? null : () => onSelected!(!selected),
      excludeSemantics: true,
      child: Material(
        type: MaterialType.transparency,
        child: InkWell(
          onTap: onSelected == null ? null : () => onSelected!(!selected),
          borderRadius: Radii.pill,
          splashFactory: NoSplash.splashFactory,
          child: ConstrainedBox(
            constraints: const BoxConstraints(minHeight: Sizes.touch),
            child: Center(
              widthFactor: 1,
              child: ClaySurface(
                level: selected ? ClayLevel.elevated : ClayLevel.subtle,
                onPrimary: selected,
                selectedControl: true,
                color: selected ? colors.primary : colors.surface,
                borderRadius: Radii.pill,
                child: SizedBox(
                  height: Sizes.chip,
                  child: Padding(
                    padding: const EdgeInsets.symmetric(horizontal: 15),
                    child: Row(
                      mainAxisSize: MainAxisSize.min,
                      children: [
                        if (selected) ...[
                          Icon(Symbols.check_rounded, size: Sizes.iconXs, color: foreground),
                          const SizedBox(width: 6),
                        ],
                        Text(
                          label,
                          style: AppType.labelM.copyWith(
                            color: foreground,
                            fontWeight: selected ? FontWeight.w600 : FontWeight.w500,
                          ),
                        ),
                      ],
                    ),
                  ),
                ),
              ),
            ),
          ),
        ),
      ),
    );
  }
}

/// Segmented tabs on an inset track (Income/Expense, Bought/Sold/Listed, Level A/B).
class StSegmentedTabs extends StatelessWidget {
  const StSegmentedTabs({required this.labels, required this.selectedIndex, required this.onChanged, super.key})
    : assert(labels.length >= 2, 'Segmented tabs need at least two segments.');

  final List<String> labels;
  final int selectedIndex;
  final ValueChanged<int> onChanged;

  @override
  Widget build(BuildContext context) {
    final colors = AppColors.of(context);
    // The 4 dp track padding sits inside each segment's hit area, so every segment is a
    // full 48 dp target while the selected pill keeps its 40 dp look.
    return ClaySurface(
      level: ClayLevel.inset,
      borderRadius: Radii.pill,
      child: Row(
        children: [
          for (var i = 0; i < labels.length; i++)
            Expanded(
              child: Semantics(
                container: true,
                button: true,
                selected: i == selectedIndex,
                label: labels[i],
                onTap: () => onChanged(i),
                excludeSemantics: true,
                child: Material(
                  type: MaterialType.transparency,
                  child: InkWell(
                    onTap: () => onChanged(i),
                    borderRadius: Radii.pill,
                    splashFactory: NoSplash.splashFactory,
                    child: ConstrainedBox(
                      constraints: const BoxConstraints(minHeight: Sizes.touch),
                      child: Padding(
                        padding: const EdgeInsets.all(Space.s1),
                        child: i == selectedIndex
                            ? ClaySurface(
                                level: ClayLevel.elevated,
                                selectedControl: true,
                                color: colors.surface,
                                borderRadius: Radii.pill,
                                child: _SegmentLabel(text: labels[i], selected: true),
                              )
                            : _SegmentLabel(text: labels[i], selected: false),
                      ),
                    ),
                  ),
                ),
              ),
            ),
        ],
      ),
    );
  }
}

class _SegmentLabel extends StatelessWidget {
  const _SegmentLabel({required this.text, required this.selected});

  final String text;
  final bool selected;

  @override
  Widget build(BuildContext context) {
    final colors = AppColors.of(context);
    return SizedBox(
      height: Sizes.touch - 8,
      child: Center(
        child: Text(
          text,
          style: AppType.bodyM.copyWith(
            color: selected ? colors.textPrimary : colors.textSecondary,
            fontWeight: selected ? FontWeight.w600 : FontWeight.w500,
          ),
        ),
      ),
    );
  }
}

/// A selectable card (design system §10.4 "radio cards"): an optional icon tile, a
/// title and a description, with a radio circle or, for [multiple], a check box. The
/// whole card is one 48 dp target and one focus node. A selected single-choice card
/// rises to elevated clay; every selected card also gets a 2 dp Cyprus outline and a
/// filled indicator, so the state never depends on depth alone. Multiple-choice cards
/// stay subtle when selected, so several selections never exceed the elevated budget.
class StSelectCard extends StatelessWidget {
  const StSelectCard({
    required this.title,
    required this.selected,
    required this.onTap,
    this.description,
    this.icon,
    this.trailing,
    this.multiple = false,
    super.key,
  });

  final String title;
  final String? description;
  final IconData? icon;

  /// Extra content under the description (for example a status pill).
  final Widget? trailing;
  final bool selected;

  /// Null disables the card.
  final VoidCallback? onTap;
  final bool multiple;

  @override
  Widget build(BuildContext context) {
    final colors = AppColors.of(context);
    final enabled = onTap != null;
    final rises = selected && !multiple;
    final indicator = Container(
      width: 22,
      height: 22,
      decoration: BoxDecoration(
        shape: multiple ? BoxShape.rectangle : BoxShape.circle,
        borderRadius: multiple ? BorderRadius.circular(6) : null,
        color: selected ? colors.primary : Colors.transparent,
        border: Border.all(color: selected ? colors.primary : colors.borderStrong, width: 1.5),
      ),
      child: selected ? Icon(Symbols.check_rounded, size: 14, color: colors.onPrimary) : null,
    );
    return Semantics(
      container: true,
      checked: selected,
      inMutuallyExclusiveGroup: !multiple,
      enabled: enabled,
      label: description == null ? title : '$title. $description',
      onTap: onTap,
      excludeSemantics: trailing == null,
      child: Material(
        type: MaterialType.transparency,
        child: InkWell(
          onTap: onTap,
          borderRadius: Radii.card,
          splashFactory: NoSplash.splashFactory,
          child: ClaySurface(
            level: rises ? ClayLevel.elevated : ClayLevel.subtle,
            selectedControl: rises,
            borderRadius: Radii.card,
            border: Border.all(color: selected ? colors.primary : colors.hairline, width: selected ? 2 : 1),
            padding: const EdgeInsets.all(Space.s4),
            child: ConstrainedBox(
              constraints: const BoxConstraints(minHeight: Sizes.touch - Space.s4),
              child: Row(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  if (icon != null) ...[
                    Icon(icon, size: Sizes.icon, color: enabled ? colors.primary : colors.textDisabled),
                    const SizedBox(width: Space.s3),
                  ],
                  Expanded(
                    child: Column(
                      crossAxisAlignment: CrossAxisAlignment.start,
                      mainAxisSize: MainAxisSize.min,
                      children: [
                        ExcludeSemantics(
                          excluding: trailing != null,
                          child: Text(
                            title,
                            style: AppType.titleS.copyWith(color: enabled ? colors.textPrimary : colors.textDisabled),
                          ),
                        ),
                        if (description != null) ...[
                          const SizedBox(height: 2),
                          ExcludeSemantics(
                            excluding: trailing != null,
                            child: Text(
                              description!,
                              style: AppType.bodyM.copyWith(
                                color: enabled ? colors.textSecondary : colors.textDisabled,
                              ),
                            ),
                          ),
                        ],
                        if (trailing != null) ...[const SizedBox(height: Space.s2), trailing!],
                      ],
                    ),
                  ),
                  const SizedBox(width: Space.s3),
                  indicator,
                ],
              ),
            ),
          ),
        ),
      ),
    );
  }
}
