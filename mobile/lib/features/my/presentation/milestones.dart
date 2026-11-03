/// Referral milestone boxes (UI_SPEC §9; screen spec §8.3; D-080 item 8): MY shows them
/// under the rewards, and the milestones page (opened from TEAM's link card) shows the
/// same boxes. The server counts the referrals, decides each box's state and credits a
/// claim; the app only shows the state and sends the claim with an `Idempotency-Key`.
/// The credit raises the listing capacity only: never cash, never part of Total Reward.
library;

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../../app/routes.dart';
import '../../../core/network/api_failure.dart';
import '../../../core/network/idempotency.dart';
import '../../../design/design.dart';
import '../../shared/loading.dart';
import '../../shared/record_list.dart';
import '../../shared/screen_parts.dart';
import '../../team/application/team_providers.dart';
import '../../team/data/team_models.dart';

MilestoneState milestoneStateOf(MilestoneStatus status) => switch (status) {
  MilestoneStatus.locked => MilestoneState.locked,
  MilestoneStatus.claimable => MilestoneState.claimable,
  MilestoneStatus.claimed => MilestoneState.claimed,
};

/// The three boxes with their claim actions.
class MilestoneBoxes extends ConsumerStatefulWidget {
  const MilestoneBoxes({super.key});

  @override
  ConsumerState<MilestoneBoxes> createState() => _MilestoneBoxesState();
}

class _MilestoneBoxesState extends ConsumerState<MilestoneBoxes> {
  final Map<String, ActionKey> _keys = {};
  final Map<String, String> _errors = {};
  String? _claiming;

  Future<void> _claim(Milestone milestone) async {
    final key = _keys.putIfAbsent(milestone.code, ActionKey.new);
    setState(() {
      _claiming = milestone.code;
      _errors.remove(milestone.code);
    });
    try {
      await ref.read(teamRepositoryProvider).claimMilestone(milestone.code, action: key.next());
      key.settle();
      if (!mounted) return;
      setState(() => _claiming = null);
      showStSnackbar(context, 'Milestone claimed: ${milestone.reward.display} listing capacity credit');
      await ref.read(milestonesProvider.notifier).refresh();
    } on ApiFailure catch (failure) {
      key.settle(failure);
      if (!mounted) return;
      setState(() {
        _claiming = null;
        _errors[milestone.code] = AccountText.of(failure);
      });
      // A box that changed on the server (already claimed, not yet open) is re-read.
      if (failure.kind == ApiFailureKind.conflict || failure.kind == ApiFailureKind.idempotencyKeyReused) {
        await ref.read(milestonesProvider.notifier).refresh();
      }
    }
  }

  @override
  Widget build(BuildContext context) {
    final state = ref.watch(milestonesProvider);
    final value = state.value;
    final failure = state.failure;
    if (value == null) {
      if (state.phase == LoadPhase.failed && failure != null) {
        return failureState(failure, ref.read(milestonesProvider.notifier).refresh);
      }
      return const DelayedSkeleton(child: SkeletonRows(count: 3));
    }
    final colors = AppColors.of(context);
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        for (final milestone in value.milestones) ...[
          StMilestoneBox(
            required: milestone.requiredReferrals,
            completed: milestone.completedReferrals,
            reward: milestone.reward.display,
            state: milestoneStateOf(milestone.status),
            claiming: _claiming == milestone.code,
            onClaim: _claiming == null ? () => _claim(milestone) : null,
            error: _errors[milestone.code],
          ),
          const SizedBox(height: Space.s3),
        ],
        if (value.note != null) NoteText(value.note!, style: AppType.caption.copyWith(color: colors.textTertiary)),
      ],
    );
  }
}

/// The milestones page (TEAM's link card opens it, C-10).
class MilestonesPage extends ConsumerWidget {
  const MilestonesPage({super.key});

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final notifier = ref.read(milestonesProvider.notifier);
    final completed = ref.watch(milestonesProvider).value?.completedReferrals;
    return RecordPage(
      title: 'Referral milestones',
      fallback: Routes.my,
      onRefresh: notifier.refresh,
      children: [
        if (completed != null) ...[
          NoteText(
            completed == 1
                ? '1 direct referral with a completed purchase'
                : '$completed direct referrals with a completed purchase',
          ),
          const SizedBox(height: Space.s3),
        ],
        const MilestoneBoxes(),
      ],
    );
  }
}
