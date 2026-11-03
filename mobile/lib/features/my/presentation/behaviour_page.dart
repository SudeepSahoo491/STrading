/// Behaviour points (UI_SPEC §9; screen spec §8.2; D-076): the meter with the server's
/// "8.0 / 10", the restriction in plain words, "Ask for help" while a case is open, and
/// the History and Rules tabs.
///
/// The server decides every deduction, recovery, restriction and case; this screen only
/// shows them. Asking for help opens nothing new on the device and promises no outcome:
/// staff look at the case, and the server reports any change. The words "banned" and
/// "permanent" never appear (D-076).
library;

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:material_symbols_icons/symbols.dart';

import '../../../app/routes.dart';
import '../../../core/format/display_format.dart';
import '../../../core/network/api_failure.dart';
import '../../../design/design.dart';
import '../../shared/loading.dart';
import '../../shared/record_list.dart';
import '../../shared/screen_parts.dart';
import '../application/my_providers.dart';
import '../data/my_models.dart';

abstract final class BehaviourText {
  static const String restrictedTitle = 'Your account is restricted';
  static const String restrictedLine =
      'Buying, selling and other financial actions are paused. Sign-in, your history, rewards and commission stay available.';
  static const String helpRequested = 'Help requested. STrading support will look at your case.';
  static const String helpSent = 'Help requested';
  static const String noRules = "The rules text isn't available right now.";

  static String reason(RestrictionSource source) => switch (source) {
    RestrictionSource.behaviourFloor => 'Behaviour points reached the 4.0 floor.',
    RestrictionSource.referralAccountability => 'Your referrals are being reviewed.',
    RestrictionSource.adminDecision => 'A STrading staff decision.',
  };
}

enum _BehaviourTab { history, rules }

class BehaviourPage extends ConsumerStatefulWidget {
  const BehaviourPage({super.key});

  @override
  ConsumerState<BehaviourPage> createState() => _BehaviourPageState();
}

class _BehaviourPageState extends ConsumerState<BehaviourPage> {
  _BehaviourTab _tab = _BehaviourTab.history;
  bool _asking = false;
  String? _error;

  Future<void> _refresh() async {
    await Future.wait([
      ref.read(behaviourProvider.notifier).refresh(),
      ref.read(behaviourHistoryProvider.notifier).refresh(),
    ]);
  }

  Future<void> _askForHelp() async {
    setState(() {
      _asking = true;
      _error = null;
    });
    try {
      await ref.read(myRepositoryProvider).requestHelp();
      if (!mounted) return;
      setState(() => _asking = false);
      showStSnackbar(context, BehaviourText.helpSent);
      await ref.read(behaviourProvider.notifier).refresh();
    } on ApiFailure catch (failure) {
      if (!mounted) return;
      setState(() {
        _asking = false;
        _error = AccountText.of(failure);
      });
      if (failure.kind == ApiFailureKind.conflict) await ref.read(behaviourProvider.notifier).refresh();
    }
  }

  @override
  Widget build(BuildContext context) {
    final summary = ref.watch(behaviourProvider);
    final history = ref.watch(behaviourHistoryProvider);
    final historyNotifier = ref.read(behaviourHistoryProvider.notifier);
    final value = summary.value;
    final failure = summary.failure;
    return RecordPage(
      title: 'Behaviour points',
      fallback: Routes.my,
      onRefresh: _refresh,
      onNearEnd: _tab == _BehaviourTab.history ? historyNotifier.loadMore : null,
      children: [
        if (value == null)
          summary.phase == LoadPhase.failed && failure != null
              ? failureState(failure, _refresh)
              : const DelayedSkeleton(child: SkeletonRows(count: 2))
        else ...[
          StCard(
            child: StBehaviourMeter(display: value.display, points: value.meterPoints, restricted: value.restricted),
          ),
          if (value.restricted) ...[
            const SizedBox(height: Space.s4),
            _RestrictedPanel(summary: value, asking: _asking, error: _error, onAsk: _askForHelp),
          ],
          const SizedBox(height: Space.s6),
          StSegmentedTabs(
            labels: const ['History', 'Rules'],
            selectedIndex: _tab.index,
            onChanged: (index) => setState(() => _tab = _BehaviourTab.values[index]),
          ),
          const SizedBox(height: Space.s4),
          if (_tab == _BehaviourTab.history)
            PagedRecords<BehaviourEvent>(
              state: history,
              onRetry: historyNotifier.refresh,
              onLoadMore: historyNotifier.loadMore,
              empty: const StStateBlock(
                motif: SpotMotif.ledger,
                title: 'No changes yet',
                message: 'Every change to your behaviour points appears here.',
              ),
              row: (item) => BehaviourEventRow(event: item),
            )
          else
            _RulesView(summary: value),
        ],
      ],
    );
  }
}

/// While restricted (D-076 item 3): the reasons in plain words and the help request.
class _RestrictedPanel extends StatelessWidget {
  const _RestrictedPanel({required this.summary, required this.asking, required this.error, required this.onAsk});

  final BehaviourSummary summary;
  final bool asking;
  final String? error;
  final VoidCallback onAsk;

  @override
  Widget build(BuildContext context) {
    final colors = AppColors.of(context);
    // The help request is the screen's one primary action, below the card (no raised
    // button inside a card, design system §6.4).
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        StCard(
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              const Align(
                alignment: Alignment.centerLeft,
                child: StStatusPill(family: StatusFamily.restricted, label: 'Restricted', icon: Symbols.lock_rounded),
              ),
              const SizedBox(height: Space.s2),
              Semantics(
                container: true,
                header: true,
                child: Text(BehaviourText.restrictedTitle, style: AppType.titleS.copyWith(color: colors.textPrimary)),
              ),
              const SizedBox(height: Space.s1),
              const NoteText(BehaviourText.restrictedLine),
              for (final source in summary.restrictions) ...[
                const SizedBox(height: Space.s1),
                NoteText(BehaviourText.reason(source)),
              ],
            ],
          ),
        ),
        const SizedBox(height: Space.s3),
        if (summary.canAskForHelp)
          StButton(
            label: 'Ask for help',
            icon: Symbols.support_rounded,
            loading: asking,
            expand: true,
            onPressed: onAsk,
          )
        else if (summary.helpRequested)
          const StBanner(
            family: StatusFamily.info,
            icon: Symbols.check_circle_rounded,
            message: BehaviourText.helpRequested,
          ),
        if (error != null) ...[
          const SizedBox(height: Space.s2),
          Semantics(
            container: true,
            liveRegion: true,
            child: Text(error!, style: AppType.bodyS.copyWith(color: colors.errorText)),
          ),
        ],
      ],
    );
  }
}

/// One behaviour event: the server's description, the date, the change (neutral, with
/// its sign) and before → after, and the related order's ID when there is one.
class BehaviourEventRow extends StatelessWidget {
  const BehaviourEventRow({required this.event, super.key});

  final BehaviourEvent event;

  @override
  Widget build(BuildContext context) {
    final colors = AppColors.of(context);
    final when = formatDateTime(event.createdAt);
    final change = event.change.startsWith('-') ? '−${event.change.substring(1)}' : event.change;
    final spokenChange = event.change.startsWith('-')
        ? 'minus ${event.change.substring(1)}'
        : event.change.startsWith('+')
        ? 'plus ${event.change.substring(1)}'
        : event.change;
    final order = event.orderId;
    return Semantics(
      container: true,
      label:
          '${event.description}, $when, change $spokenChange, from ${event.pointsBefore} to ${event.pointsAfter}'
          '${order == null ? '' : ', order ${spellOut(order)}'}',
      excludeSemantics: true,
      child: Padding(
        padding: const EdgeInsets.symmetric(horizontal: Space.s4, vertical: Space.s3),
        child: Row(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            const StIconTile(icon: Symbols.monitoring_rounded),
            const SizedBox(width: Space.s3),
            Expanded(
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Text(event.description, style: AppType.titleS.copyWith(color: colors.textPrimary)),
                  Text(when, style: AppType.caption.copyWith(color: colors.textTertiary)),
                  const SizedBox(height: Space.s1),
                  Text(
                    '${event.pointsBefore} → ${event.pointsAfter}',
                    style: AppType.bodyS.copyWith(color: colors.textSecondary),
                  ),
                  if (order != null) Text('Order $order', style: AppType.monoId.copyWith(color: colors.textSecondary)),
                ],
              ),
            ),
            const SizedBox(width: Space.s3),
            Text(change, style: AppType.amountM.copyWith(color: colors.textPrimary)),
          ],
        ),
      ),
    );
  }
}

class _RulesView extends StatelessWidget {
  const _RulesView({required this.summary});

  final BehaviourSummary summary;

  @override
  Widget build(BuildContext context) {
    final colors = AppColors.of(context);
    final text = summary.rulesText;
    return StCard(
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          NoteText(text ?? BehaviourText.noRules, style: AppType.bodyM.copyWith(color: colors.textPrimary)),
          const SizedBox(height: Space.s3),
          NoteText(
            'Rules version ${summary.rulesVersion}',
            style: AppType.caption.copyWith(color: colors.textTertiary),
          ),
        ],
      ),
    );
  }
}
