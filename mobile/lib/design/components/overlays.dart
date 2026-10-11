/// Dialogs and bottom sheets (design system §10.5). Dialogs only confirm destructive
/// or irreversible actions; tapping the scrim never confirms. Sheets hold short tasks.
library;

import 'package:flutter/material.dart';

import '../tokens/colors.dart';
import '../tokens/spacing.dart';
import '../tokens/typography.dart';
import 'buttons.dart';

/// Shows a confirmation dialog and resolves to true only when the user confirms.
Future<bool> showStConfirmDialog(
  BuildContext context, {
  required String title,
  required String message,
  required String confirmLabel,
  String cancelLabel = 'Keep',
  bool destructive = true,
}) async {
  final result = await showDialog<bool>(
    context: context,
    barrierDismissible: true,
    builder: (context) {
      final colors = AppColors.of(context);
      return AlertDialog(
        title: Text(title),
        content: Text(message, style: AppType.bodyM.copyWith(color: colors.textSecondary)),
        actionsPadding: const EdgeInsets.fromLTRB(Space.s4, 0, Space.s4, Space.s4),
        actions: [
          StButton.secondary(label: cancelLabel, onPressed: () => Navigator.of(context).pop(false)),
          if (destructive)
            StButton.destructive(label: confirmLabel, onPressed: () => Navigator.of(context).pop(true))
          else
            StButton(label: confirmLabel, onPressed: () => Navigator.of(context).pop(true)),
        ],
      );
    },
  );
  return result ?? false;
}

/// Shows a modal bottom sheet with the Cyprus Clay sheet style.
Future<T?> showStBottomSheet<T>(BuildContext context, {required String title, required WidgetBuilder builder}) {
  // On the root navigator: the sheet and its scrim cover the whole app, including the
  // tab bar (found on the device: a sheet opened from a tab slid under the tab bar).
  return showModalBottomSheet<T>(
    context: context,
    useRootNavigator: true,
    isScrollControlled: true,
    useSafeArea: true,
    builder: (context) {
      final colors = AppColors.of(context);
      return Padding(
        padding: EdgeInsets.only(
          left: Space.s4,
          right: Space.s4,
          bottom: MediaQuery.viewInsetsOf(context).bottom + Space.s4,
        ),
        child: Column(
          mainAxisSize: MainAxisSize.min,
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Semantics(
              header: true,
              child: Text(title, style: AppType.titleL.copyWith(color: colors.textPrimary)),
            ),
            const SizedBox(height: Space.s3),
            builder(context),
          ],
        ),
      );
    },
  );
}
