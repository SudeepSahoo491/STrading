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
