/// The TEAM tab root (UI_SPEC §8; screen spec §7): the referral card, the dashboard
/// cards, the milestones link card, Level A and Level B, the referral dashboard group
/// and the commission history entry.
///
/// * Every count, amount and status is the server's (`GET /v1/team`, `/v1/referral/*`).
///   Commission is platform credit: it carries the credit glyph and the server's label,
///   never "cash" or a balance.
/// * Level A shows the username, eligible purchases and the caller's own commission
///   (D-069); never a phone number. Level B shows masked usernames and the server's count
///   only, under "Commission: ₹0 from Level B"; the contract carries no amount for it.
/// * Share: the link exists only once the referral domain is configured (D-6). Until then
///   the action says "Share link not available yet". With a link, the app copies it; no
///   share-sheet mechanism or package is part of the app yet.
/// * Attribution, qualification, accountability and restrictions are decided by the
///   server; a paused code (`BLOCKED`) is shown as the server reports it.
library;

import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';
import 'package:material_symbols_icons/symbols.dart';

import '../../../app/routes.dart';
import '../../../core/format/display_format.dart';
import '../../../core/network/connectivity.dart';
import '../../../design/design.dart';
import '../../shared/loading.dart';
import '../../shared/record_list.dart';
import '../../shared/screen_parts.dart';
import '../application/team_providers.dart';
import '../data/team_models.dart';

enum TeamLevel { a, b }

abstract final class TeamText {
  static const String commissionLabel = 'Referral commission';

  /// Owner change request #15: the Level A rate, stated once on the Team page.
  static String commissionRate(int bps) {
    final whole = bps ~/ 100;
    final rest = bps % 100;
    final percent = rest == 0 ? '$whole' : '$whole.${rest.toString().padLeft(2, '0').replaceFirst(RegExp(r'0$'), '')}';
    return 'You receive a $percent% referral commission on each completed purchase made by your '
        'Level A referrals.';
  }

  static const String levelBCommission = 'Commission: ₹0 from Level B';
  static const String shareUnavailable = 'Share link not available yet';
  static const String codePaused = "Your referral code is paused. New sign-ups can't use it right now.";
  static const String noReferrals = 'No referrals yet';
  static const String noReferralsLine = 'People who join with your referral link appear here.';

  static String people(int count) => count == 1 ? '1 person' : '$count people';

  static String purchases(int count) => count == 1 ? '1 eligible purchase' : '$count eligible purchases';
}

class TeamPage extends ConsumerStatefulWidget {
  const TeamPage({super.key});

  @override
  ConsumerState<TeamPage> createState() => _TeamPageState();
}

class _TeamPageState extends ConsumerState<TeamPage> {
  TeamLevel _level = TeamLevel.a;

  Future<void> _refresh() async {
    await Future.wait([
      ref.read(teamProvider.notifier).refresh(),
      ref.read(milestonesProvider.notifier).refresh(),
      _level == TeamLevel.a ? ref.read(levelAProvider.notifier).refresh() : ref.read(levelBProvider.notifier).refresh(),
    ]);
  }

  void _loadMore() => _level == TeamLevel.a
      ? ref.read(levelAProvider.notifier).loadMore()
      : ref.read(levelBProvider.notifier).loadMore();

  @override
  Widget build(BuildContext context) {
    final offline = ref.watch(connectivityProvider) == ConnectivityStatus.offline;
    final team = ref.watch(teamProvider);
    final side = recordSideMargin(context);
    final failure = team.failure;
    final value = team.value;
    return ClayScope(
      child: Scaffold(
        appBar: const StTabTopBar(title: 'Team', messageBox: MessageBoxButton()),
        body: ReconnectRefresher(
          onReconnect: _refresh,
          child: RefreshIndicator(
            onRefresh: _refresh,
            child: NotificationListener<ScrollNotification>(
              onNotification: (n) => nearEnd(n, _loadMore),
              child: ListView(
                physics: const AlwaysScrollableScrollPhysics(),
                padding: EdgeInsets.fromLTRB(side, Space.s2, side, Space.s8),
                children: [
                  const OfflineBanner(),
                  if (offline)
                    StOfflineState(onRetry: _refresh)
                  else if (team.phase == LoadPhase.failed && failure != null && value == null)
                    failureState(failure, _refresh)
                  else if (value == null)
                    const DelayedSkeleton(child: _TeamSkeleton())
                  else ...[
                    ReferralCard(referral: value.referral),
                    const SizedBox(height: Space.s4),
                    _StatGrid(dashboard: value.dashboard),
                    const SizedBox(height: Space.s2),
                    NoteText(value.dashboard.label ?? TeamText.commissionLabel),
                    if (value.dashboard.commissionRateBps case final bps?) ...[
                      const SizedBox(height: Space.s2),
                      NoteText(TeamText.commissionRate(bps)),
                    ],
                    const SizedBox(height: Space.s4),
                    const _MilestoneLink(),
                    const SizedBox(height: Space.s6),
                    StSegmentedTabs(
                      labels: const ['Level A', 'Level B'],
                      selectedIndex: _level.index,
                      onChanged: (index) => setState(() => _level = TeamLevel.values[index]),
                    ),
                    const SizedBox(height: Space.s4),
                    if (_level == TeamLevel.a) const _LevelAList() else const _LevelBList(),
                    const SectionHeading('Referral dashboard'),
                    _DashboardGroup(dashboard: value.dashboard),
                    const SizedBox(height: Space.s4),
                    StCard(
                      padding: EdgeInsets.zero,
                      child: StListRow(
                        leading: const StIconTile(credit: true),
                        title: 'Commission history',
                        trailing: const Icon(Symbols.chevron_right_rounded),
                        onTap: () => context.push(Routes.teamCommissions),
                      ),
                    ),
                  ],
                ],
              ),
            ),
          ),
        ),
      ),
    );
  }
}

class _TeamSkeleton extends StatelessWidget {
  const _TeamSkeleton();

  @override
  Widget build(BuildContext context) => const Column(
    crossAxisAlignment: CrossAxisAlignment.start,
    children: [
      StSkeleton(width: 160, height: 14),
      SizedBox(height: Space.s3),
      StSkeleton(height: 48),
      SizedBox(height: Space.s5),
      SkeletonRows(count: 3),
    ],
  );
}

/// The referral card (design system §10.2): the code in an inset well with Copy, and the
/// share action, disabled until the server supplies a link (D-6).
class ReferralCard extends StatelessWidget {
  const ReferralCard({required this.referral, super.key});

  final ReferralCode referral;

  Future<void> _copy(BuildContext context, String value, String what) async {
    await Clipboard.setData(ClipboardData(text: value));
    if (context.mounted) showStSnackbar(context, '$what copied');
  }

  @override
  Widget build(BuildContext context) {
    final colors = AppColors.of(context);
    final paused = referral.status == ReferralCodeStatus.blocked;
    final link = referral.shareLink;
    return StCard(
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          Semantics(
            container: true,
            header: true,
            child: Text('Your referral code', style: AppType.titleS.copyWith(color: colors.textPrimary)),
          ),
          const SizedBox(height: Space.s2),
          ClaySurface(
            level: ClayLevel.inset,
            borderRadius: Radii.input,
            padding: const EdgeInsets.only(left: Space.s3),
            child: paused
                ? Semantics(
                    container: true,
                    label: 'Referral code ${spellOut(referral.code)}, paused',
                    excludeSemantics: true,
                    child: SizedBox(
                      height: Sizes.touch + Space.s2,
                      child: Row(
                        children: [
                          Expanded(
                            child: Text(
                              referral.code,
                              style: AppType.monoId.copyWith(fontSize: 16, color: colors.textSecondary),
                            ),
                          ),
                          const Padding(
                            padding: EdgeInsets.only(right: Space.s3),
                            child: StStatusPill(
                              family: StatusFamily.restricted,
                              label: 'Paused',
                              icon: Symbols.pause_circle_rounded,
                            ),
                          ),
                        ],
                      ),
                    ),
                  )
                // Its own node: the code is read with its label, never merged into the card
                // (found on the device, D-098).
                : Semantics(
                    container: true,
                    child: StCopyField(
                      label: 'Referral code',
                      value: referral.code,
                      copy: (value) => _copy(context, value, 'Referral code'),
                    ),
                  ),
          ),
          if (paused) ...[
            const SizedBox(height: Space.s3),
            const StBanner(family: StatusFamily.restricted, icon: Symbols.lock_rounded, message: TeamText.codePaused),
          ],
          const SizedBox(height: Space.s3),
          if (link == null || paused) ...[
            const StButton.secondary(label: 'Share link', icon: Symbols.share_rounded, onPressed: null, expand: true),
            if (!paused) ...[
              const SizedBox(height: Space.s1),
              Semantics(
                container: true,
                child: Text(
                  TeamText.shareUnavailable,
                  textAlign: TextAlign.center,
                  style: AppType.caption.copyWith(color: colors.textTertiary),
                ),
              ),
            ],
          ] else
            StButton.secondary(
              label: 'Copy invite link',
              icon: Symbols.link_rounded,
              expand: true,
              onPressed: () => _copy(context, link, 'Invite link'),
            ),
        ],
      ),
    );
  }
}

/// The four dashboard cards (2 × 2): two counts and two commission values (credit).
class _StatGrid extends StatelessWidget {
  const _StatGrid({required this.dashboard});

  final ReferralDashboard dashboard;

  @override
  Widget build(BuildContext context) {
    final cards = [
      StStatCard(label: 'Total direct referrals', value: '${dashboard.totalDirectReferrals}'),
      StStatCard(label: 'Level A transactions', value: '${dashboard.levelATransactions}'),
      StStatCard(label: 'Commission today', value: dashboard.commissionToday.display, credit: true),
      StStatCard(label: 'Commission total', value: dashboard.commissionTotal.display, credit: true),
    ];
    // One column under large text, so labels and amounts never clip.
    if (stacksAtTextScale(context)) {
      return Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          for (var i = 0; i < cards.length; i++) ...[if (i > 0) const SizedBox(height: Space.s2), cards[i]],
        ],
      );
    }
    Widget pair(Widget a, Widget b) => IntrinsicHeight(
      child: Row(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          Expanded(child: a),
          const SizedBox(width: Space.s2),
          Expanded(child: b),
        ],
      ),
    );
    return Column(
      children: [
        pair(cards[0], cards[1]),
        const SizedBox(height: Space.s2),
        pair(cards[2], cards[3]),
      ],
    );
  }
}

/// The milestones link card (C-10): the nearest box's progress from the server; it
/// opens the milestone boxes in MY.
class _MilestoneLink extends ConsumerWidget {
  const _MilestoneLink();

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final colors = AppColors.of(context);
    final milestones = ref.watch(milestonesProvider).value;
    final nearest = milestones?.nearest;
    final String? progress = switch ((milestones, nearest)) {
      (null, _) => null,
      (_, null) => 'All milestone boxes claimed',
      (_, final Milestone m) when m.status == MilestoneStatus.claimable =>
        '${m.requiredReferrals} referrals: ready to claim',
      (_, final Milestone m) => '${m.completedReferrals} / ${m.requiredReferrals} referrals with a completed purchase',
    };
    return StCard(
      onTap: () => context.go(Routes.myMilestones),
      semanticLabel: progress == null ? 'Referral milestones' : 'Referral milestones, $progress',
      child: ExcludeSemantics(
        child: Row(
          children: [
            const StIconTile(icon: Symbols.flag_rounded),
            const SizedBox(width: Space.s3),
            Expanded(
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Text('Referral milestones', style: AppType.titleS.copyWith(color: colors.textPrimary)),
                  if (progress != null) Text(progress, style: AppType.bodyS.copyWith(color: colors.textSecondary)),
                ],
              ),
            ),
            const Icon(Symbols.chevron_right_rounded),
          ],
        ),
      ),
    );
  }
}

class _LevelAList extends ConsumerWidget {
  const _LevelAList();

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final state = ref.watch(levelAProvider);
    final notifier = ref.read(levelAProvider.notifier);
    return PagedRecords<LevelAReferral>(
      state: state,
      onRetry: notifier.refresh,
      onLoadMore: notifier.loadMore,
      empty: const StStateBlock(motif: SpotMotif.team, title: TeamText.noReferrals, message: TeamText.noReferralsLine),
      row: (item) => LevelARow(item: item),
    );
  }
}

/// One direct referral: username, joined date, eligible purchases and the caller's
/// commission from them (credit). Never a phone number (D-069).
class LevelARow extends StatelessWidget {
  const LevelARow({required this.item, super.key});

  final LevelAReferral item;

  @override
  Widget build(BuildContext context) {
    final colors = AppColors.of(context);
    final purchases = TeamText.purchases(item.eligiblePurchases);
    final joined = 'Joined ${formatDate(item.joinedAt)}';
    return Semantics(
      container: true,
      label: '${item.username}, $joined, $purchases, commission ${item.commission.display}, platform credit',
      excludeSemantics: true,
      child: Padding(
        padding: const EdgeInsets.symmetric(horizontal: Space.s4, vertical: Space.s3),
        child: Row(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            const StIconTile(icon: Symbols.person_rounded),
            const SizedBox(width: Space.s3),
            Expanded(
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Text(item.username, style: AppType.titleS.copyWith(color: colors.textPrimary)),
                  Text(joined, style: AppType.caption.copyWith(color: colors.textTertiary)),
                  const SizedBox(height: Space.s1),
                  Text(purchases, style: AppType.bodyS.copyWith(color: colors.textSecondary)),
                  const SizedBox(height: Space.s1),
                  StCreditChip(text: item.commission.display, label: 'Commission'),
                ],
              ),
            ),
          ],
        ),
      ),
    );
  }
}

class _LevelBList extends ConsumerWidget {
  const _LevelBList();

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final colors = AppColors.of(context);
    final state = ref.watch(levelBProvider);
    final notifier = ref.read(levelBProvider.notifier);
    final total = state.meta?.totalCount;
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        NoteText(TeamText.levelBCommission, style: AppType.titleS.copyWith(color: colors.textPrimary)),
        if (total != null) NoteText('${TeamText.people(total)} referred by your Level A'),
        const SizedBox(height: Space.s3),
        PagedRecords<LevelBReferral>(
          state: state,
          onRetry: notifier.refresh,
          onLoadMore: notifier.loadMore,
          empty: const StStateBlock(
            motif: SpotMotif.team,
            title: 'No Level B yet',
            message: 'People your Level A invite appear here.',
          ),
          row: (item) => Semantics(
            container: true,
            label: 'Level B, ${item.maskedUsername}',
            excludeSemantics: true,
            child: StListRow(
              leading: const StIconTile(icon: Symbols.person_outline_rounded),
              title: item.maskedUsername,
            ),
          ),
        ),
      ],
    );
  }
}

/// The referral dashboard group (UI_SPEC §8): counts, the eligible volume (money) and
/// commission (credit). No reversed-commission row (owner D-124).
class _DashboardGroup extends StatelessWidget {
  const _DashboardGroup({required this.dashboard});

  final ReferralDashboard dashboard;

  @override
  Widget build(BuildContext context) {
    final rows = <Widget>[
      _DashboardRow(label: 'Total referrals', value: '${dashboard.totalDirectReferrals}'),
      _DashboardRow(label: 'Active direct referrals', value: '${dashboard.activeDirectReferrals}'),
      _DashboardRow(label: 'Eligible transaction volume', value: dashboard.eligibleVolume.display),
      _DashboardRow(label: 'Commission earned', value: dashboard.commissionTotal.display, kind: _ValueKind.credit),
      if (dashboard.commissionPending.amountPaise != 0)
        _DashboardRow(
          label: 'Commission pending',
          value: dashboard.commissionPending.display,
          kind: _ValueKind.pending,
        ),
    ];
    // Stretched rows: each label sits at the start and its value at the end (found on the
    // device: the rows were centred, D-098).
    return StCard(
      padding: EdgeInsets.zero,
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          for (var i = 0; i < rows.length; i++) ...[
            if (i > 0) const Divider(indent: Space.s4, endIndent: Space.s4),
            rows[i],
          ],
        ],
      ),
    );
  }
}

enum _ValueKind { plain, credit, pending }

class _DashboardRow extends StatelessWidget {
  const _DashboardRow({required this.label, required this.value, this.kind = _ValueKind.plain});

  final String label;
  final String value;
  final _ValueKind kind;

  @override
  Widget build(BuildContext context) {
    final colors = AppColors.of(context);
    final spoken = switch (kind) {
      _ValueKind.plain => '$label, $value',
      _ValueKind.credit => '$label, $value, platform credit',
      _ValueKind.pending => '$label, $value, platform credit, pending',
    };
    final Widget? mark = switch (kind) {
      _ValueKind.plain => null,
      _ValueKind.credit => CreditGlyph(color: colors.credit, size: 16),
      _ValueKind.pending => Icon(Symbols.schedule_rounded, size: Sizes.iconXs, color: colors.warningText),
    };
    final amount = Text(
      value,
      style: AppType.amountS.copyWith(color: kind == _ValueKind.credit ? colors.credit : colors.textPrimary),
    );
    return Semantics(
      container: true,
      label: spoken,
      excludeSemantics: true,
      child: ConstrainedBox(
        constraints: const BoxConstraints(minHeight: Sizes.touch),
        child: Padding(
          padding: const EdgeInsets.symmetric(horizontal: Space.s4, vertical: Space.s3),
          child: Wrap(
            alignment: WrapAlignment.spaceBetween,
            crossAxisAlignment: WrapCrossAlignment.center,
            spacing: Space.s3,
            runSpacing: Space.s1,
            children: [
              Text(label, style: AppType.bodyM.copyWith(color: colors.textSecondary)),
              Row(
                mainAxisSize: MainAxisSize.min,
                children: [
                  if (mark != null) ...[mark, const SizedBox(width: Space.s1)],
                  amount,
                ],
              ),
            ],
          ),
        ),
      ),
    );
  }
}
