/// Payment and evidence building blocks (design system §10.6, §10.7): countdown,
/// copy field, evidence upload card, timeline item and linear progress. They only
/// present values the backend supplies; no business rule lives here.
library;

import 'dart:async';

import 'package:flutter/material.dart';
import 'package:material_symbols_icons/symbols.dart';

import '../clay/clay_surface.dart';
import '../tokens/colors.dart';
import '../tokens/depth.dart';
import '../tokens/spacing.dart';
import '../tokens/typography.dart';

/// Linear progress: an inset track with a Cyprus fill and a small Tiffany tip.
class StLinearProgress extends StatelessWidget {
  const StLinearProgress({required this.value, this.semanticLabel, super.key});

  /// 0..1, supplied by the caller.
  final double value;
  final String? semanticLabel;

  @override
  Widget build(BuildContext context) {
    final colors = AppColors.of(context);
    final fraction = value.clamp(0.0, 1.0);
    return Semantics(
      label: semanticLabel,
      value: '${(fraction * 100).round()}%',
      child: Container(
        height: 6,
        decoration: BoxDecoration(color: colors.surfaceInset, borderRadius: BorderRadius.circular(6)),
        clipBehavior: Clip.antiAlias,
        alignment: Alignment.centerLeft,
        child: FractionallySizedBox(
          widthFactor: fraction,
          child: Container(
            decoration: BoxDecoration(color: colors.primary, borderRadius: BorderRadius.circular(6)),
            alignment: Alignment.centerRight,
            child: fraction > 0 ? Container(width: 3, color: colors.accent) : null,
          ),
        ),
      ),
    );
  }
}

/// The order-lock countdown. The caller computes [remaining] from the server's
/// `lock_expires_at`; the device clock only counts down. From five minutes left the
/// strip switches to the warning family and says so in words.
class StCountdown extends StatelessWidget {
  const StCountdown({required this.remaining, required this.total, required this.label, super.key});

  static const Duration warningThreshold = Duration(minutes: 5);

  final Duration remaining;
  final Duration total;
  final String label;

  static String format(Duration remaining) {
    final value = remaining.isNegative ? Duration.zero : remaining;
    final minutes = value.inMinutes.toString().padLeft(2, '0');
    final seconds = (value.inSeconds % 60).toString().padLeft(2, '0');
    return '$minutes:$seconds';
  }

  @override
  Widget build(BuildContext context) {
    final colors = AppColors.of(context);
    final warning = remaining <= warningThreshold;
    final status = colors.status(StatusFamily.warning);
    final textColor = warning ? status.onContainer : colors.textPrimary;
    final fraction = total.inSeconds == 0 ? 0.0 : remaining.inSeconds / total.inSeconds;
    final timeText = format(remaining);
    final content = Row(
      children: [
        Icon(
          Symbols.lock_clock_rounded,
          size: Sizes.iconSm,
          color: warning ? colors.warningText : colors.status(StatusFamily.info).foreground,
        ),
        const SizedBox(width: 10),
        Expanded(
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            mainAxisSize: MainAxisSize.min,
            children: [
              Row(
                children: [
                  Flexible(
                    child: Text(
                      warning ? '5 minutes left' : label,
                      style: AppType.labelM.copyWith(color: textColor, fontWeight: FontWeight.w600),
                    ),
                  ),
                  if (warning) ...[
                    const SizedBox(width: 6),
                    Container(
                      padding: const EdgeInsets.symmetric(horizontal: 6, vertical: 1),
                      decoration: BoxDecoration(color: colors.warningMarker, borderRadius: BorderRadius.circular(6)),
                      child: Text('5 min', style: AppType.labelS.copyWith(color: colors.textPrimary)),
                    ),
                  ],
                ],
              ),
              const SizedBox(height: 6),
              StLinearProgress(value: fraction),
            ],
          ),
        ),
        const SizedBox(width: Space.s3),
        Text(timeText, style: AppType.amountM.copyWith(color: textColor)),
      ],
    );
    return Semantics(
      label: '$label, $timeText remaining',
      excludeSemantics: true,
      child: warning
          ? Container(
              padding: const EdgeInsets.symmetric(horizontal: 14, vertical: 10),
              decoration: BoxDecoration(color: status.container, borderRadius: Radii.input),
              child: content,
            )
          : ClaySurface(
              level: ClayLevel.subtle,
              borderRadius: Radii.input,
              padding: const EdgeInsets.symmetric(horizontal: 14, vertical: 10),
              child: content,
            ),
    );
  }
}

typedef CopyAction = Future<void> Function(String value);

/// A labelled value with a 48 dp copy button. After copying it shows a check for
/// 1.5 s and calls [onCopied] (for the snackbar and announcement).
class StCopyField extends StatefulWidget {
  const StCopyField({
    required this.label,
    required this.value,
    required this.copy,
    this.displayValue,
    this.monospace = true,
    this.onCopied,
    super.key,
  });

  final String label;

  /// The exact value copied (for example the full account number).
  final String value;

  /// How it is shown (for example grouped in fours); defaults to [value].
  final String? displayValue;
  final bool monospace;

  /// Usually [PlatformSecurity.copySensitive].
  final CopyAction copy;
  final VoidCallback? onCopied;

  @override
  State<StCopyField> createState() => _StCopyFieldState();
}

class _StCopyFieldState extends State<StCopyField> {
  bool _copied = false;
  Timer? _timer;

  Future<void> _copy() async {
    await widget.copy(widget.value);
    if (!mounted) return;
    setState(() => _copied = true);
    widget.onCopied?.call();
    _timer?.cancel();
    _timer = Timer(const Duration(milliseconds: 1500), () {
      if (mounted) setState(() => _copied = false);
    });
  }

  @override
  void dispose() {
    _timer?.cancel();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final colors = AppColors.of(context);
    return Padding(
      padding: const EdgeInsets.symmetric(vertical: Space.s1),
      child: Row(
        children: [
          Expanded(
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              mainAxisSize: MainAxisSize.min,
              children: [
                Text(widget.label, style: AppType.labelM.copyWith(color: colors.textSecondary)),
                Text(
                  widget.displayValue ?? widget.value,
                  style: (widget.monospace ? AppType.monoId.copyWith(fontSize: 16) : AppType.bodyL).copyWith(
                    color: colors.textPrimary,
                  ),
                ),
              ],
            ),
          ),
          Semantics(
            container: true,
            button: true,
            label: _copied ? '${widget.label} copied' : 'Copy ${widget.label.toLowerCase()}',
            onTap: _copy,
            excludeSemantics: true,
            child: SizedBox.square(
              dimension: Sizes.touch,
              child: IconButton(
                onPressed: _copy,
                icon: Icon(
                  _copied ? Symbols.check_rounded : Symbols.content_copy_rounded,
                  size: 21,
                  color: colors.primary,
                ),
              ),
            ),
          ),
        ],
      ),
    );
  }
}

/// The states of an evidence or file upload card (state spec §6).
enum EvidenceState { empty, selected, uploading, processing, ready, rejected, failed }

class StEvidenceCard extends StatelessWidget {
  const StEvidenceCard({
    required this.state,
    required this.title,
    required this.hint,
    this.fileName,
    this.sizeLabel,
    this.progress,
    this.statusText,
    this.onPick,
    this.onReplace,
    super.key,
  });

  final EvidenceState state;
  final String title;

  /// Type and size limits from the policy, for example "JPEG, PNG or WebP · up to 8 MiB".
  final String hint;
  final String? fileName;
  final String? sizeLabel;
  final double? progress;

  /// Status wording for processing, ready, rejected (with the reason) or failed.
  final String? statusText;
  final VoidCallback? onPick;
  final VoidCallback? onReplace;

  @override
  Widget build(BuildContext context) {
    final colors = AppColors.of(context);
    if (state == EvidenceState.empty) {
      // Inset well, never dashed: dashed is reserved for selling capacity.
      return Semantics(
        container: true,
        button: true,
        label: '$title. $hint',
        onTap: onPick,
        excludeSemantics: true,
        child: Material(
          type: MaterialType.transparency,
          child: InkWell(
            onTap: onPick,
            borderRadius: Radii.input,
            splashFactory: NoSplash.splashFactory,
            child: ClaySurface(
              level: ClayLevel.inset,
              borderRadius: Radii.input,
              border: Border.all(color: colors.borderStrong),
              padding: const EdgeInsets.all(Space.s4),
              child: Row(
                children: [
                  Icon(Symbols.add_photo_alternate_rounded, color: colors.primary),
                  const SizedBox(width: Space.s3),
                  Expanded(
                    child: Column(
                      crossAxisAlignment: CrossAxisAlignment.start,
                      mainAxisSize: MainAxisSize.min,
                      children: [
                        Text(title, style: AppType.titleS.copyWith(color: colors.textPrimary)),
                        Text(hint, style: AppType.caption.copyWith(color: colors.textTertiary)),
                      ],
                    ),
                  ),
                ],
              ),
            ),
          ),
        ),
      );
    }
    final (StatusFamily family, IconData icon) = switch (state) {
      EvidenceState.ready => (StatusFamily.verified, Symbols.check_circle_rounded),
      EvidenceState.rejected || EvidenceState.failed => (StatusFamily.error, Symbols.cancel_rounded),
      _ => (StatusFamily.info, Symbols.progress_activity_rounded),
    };
    final status = colors.status(family);
    return Semantics(
      container: true,
      liveRegion: true,
      child: ClaySurface(
        level: ClayLevel.subtle,
        borderRadius: Radii.input,
        padding: const EdgeInsets.all(Space.s3),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          mainAxisSize: MainAxisSize.min,
          children: [
            Row(
              children: [
                Icon(Symbols.image_rounded, color: colors.textSecondary),
                const SizedBox(width: Space.s3),
                Expanded(
                  child: Column(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    mainAxisSize: MainAxisSize.min,
                    children: [
                      Text(fileName ?? title, style: AppType.titleS.copyWith(color: colors.textPrimary)),
                      if (sizeLabel != null)
                        Text(sizeLabel!, style: AppType.caption.copyWith(color: colors.textTertiary)),
                    ],
                  ),
                ),
                if (onReplace != null && (state == EvidenceState.selected || state == EvidenceState.rejected))
                  TextButton(onPressed: onReplace, child: const Text('Replace')),
              ],
            ),
            if (state == EvidenceState.uploading) ...[
              const SizedBox(height: Space.s2),
              StLinearProgress(value: progress ?? 0, semanticLabel: 'Uploading'),
            ],
            if (statusText != null && state != EvidenceState.selected) ...[
              const SizedBox(height: Space.s2),
              Row(
                children: [
                  Icon(icon, size: Sizes.iconXs, color: status.foreground),
                  const SizedBox(width: Space.s1),
                  Expanded(
                    child: Text(statusText!, style: AppType.caption.copyWith(color: status.onContainer)),
                  ),
                ],
              ),
            ],
          ],
        ),
      ),
    );
  }
}

/// Timeline node states (state spec §4.2). The timeline only displays; actions come
/// from the backend's `next_action`.
enum TimelineNodeState { upcoming, current, done, warning, error, terminal }

class StTimelineItem extends StatelessWidget {
  const StTimelineItem({
    required this.title,
    required this.state,
    this.detail,
    this.isLast = false,
    this.terminalFamily = StatusFamily.neutral,
    super.key,
  });

  final String title;
  final TimelineNodeState state;
  final String? detail;
  final bool isLast;
  final StatusFamily terminalFamily;

  String get _stateWord => switch (state) {
    TimelineNodeState.upcoming => 'upcoming',
    TimelineNodeState.current => 'current step',
    TimelineNodeState.done => 'done',
    TimelineNodeState.warning => 'needs attention',
    TimelineNodeState.error => 'problem',
    TimelineNodeState.terminal => 'ended',
  };

  @override
  Widget build(BuildContext context) {
    final colors = AppColors.of(context);
    final Widget node = switch (state) {
      TimelineNodeState.done => _Node(
        fill: colors.primary,
        border: colors.primary,
        child: Icon(Symbols.check_rounded, size: 14, color: colors.accent),
      ),
      TimelineNodeState.current => _Node(
        fill: colors.surface,
        border: colors.primary,
        child: Container(
          width: 10,
          height: 10,
          decoration: BoxDecoration(color: colors.primary, shape: BoxShape.circle),
        ),
      ),
      TimelineNodeState.warning => _Node(
        fill: colors.status(StatusFamily.warning).container,
        border: colors.warningText,
        child: Icon(Symbols.schedule_rounded, size: 14, color: colors.warningText),
      ),
      TimelineNodeState.error => _Node(
        fill: colors.status(StatusFamily.error).container,
        border: colors.errorText,
        child: Icon(Symbols.close_rounded, size: 14, color: colors.errorText),
      ),
      TimelineNodeState.terminal => _Node(
        fill: colors.status(terminalFamily).container,
        border: colors.status(terminalFamily).foreground,
        child: Icon(Symbols.block_rounded, size: 14, color: colors.status(terminalFamily).foreground),
      ),
      TimelineNodeState.upcoming => _Node(fill: colors.surface, border: colors.borderStrong),
    };
    final connectorColor = state == TimelineNodeState.done ? colors.primary : colors.surfaceInset;
    final upcoming = state == TimelineNodeState.upcoming;
    return Semantics(
      label: '$title, $_stateWord${detail == null ? '' : ', $detail'}',
      excludeSemantics: true,
      child: IntrinsicHeight(
        child: Row(
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            SizedBox(
              width: 24,
              child: Column(
                children: [
                  node,
                  if (!isLast && state != TimelineNodeState.terminal)
                    Expanded(child: Container(width: 2, color: connectorColor)),
                ],
              ),
            ),
            const SizedBox(width: Space.s3),
            Expanded(
              child: Padding(
                padding: EdgeInsets.only(bottom: isLast ? 0 : 14),
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    Text(
                      title,
                      style: AppType.titleS.copyWith(color: upcoming ? colors.textSecondary : colors.textPrimary),
                    ),
                    if (detail != null) Text(detail!, style: AppType.caption.copyWith(color: colors.textTertiary)),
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

class _Node extends StatelessWidget {
  const _Node({required this.fill, required this.border, this.child});

  final Color fill;
  final Color border;
  final Widget? child;

  @override
  Widget build(BuildContext context) => Container(
    width: 24,
    height: 24,
    alignment: Alignment.center,
    decoration: BoxDecoration(
      color: fill,
      shape: BoxShape.circle,
      border: Border.all(color: border, width: 2),
    ),
    child: child,
  );
}

/// The wizard stepper (design system §10.6): "Step 3 of 11 · Upload" above an inset
/// 6 dp track with a Cyprus fill and a Tiffany tip. Read once as "Step 3 of 11, Upload".
class StWizardStepper extends StatelessWidget {
  const StWizardStepper({required this.step, required this.total, required this.label, super.key});

  final int step;
  final int total;
  final String label;

  @override
  Widget build(BuildContext context) {
    final colors = AppColors.of(context);
    return Semantics(
      container: true,
      label: 'Step $step of $total, $label',
      excludeSemantics: true,
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        mainAxisSize: MainAxisSize.min,
        children: [
          Text('Step $step of $total · $label', style: AppType.labelM.copyWith(color: colors.textSecondary)),
          const SizedBox(height: Space.s2),
          StLinearProgress(value: total == 0 ? 0 : step / total),
        ],
      ),
    );
  }
}
