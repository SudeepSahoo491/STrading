/// The MY tab root (UI_SPEC §9; screen spec §8.1): the account header, the rewards panel,
/// behaviour points, the referral milestone boxes and the list groups (Records, Account,
/// Legal) with Log out. The promotional bonus is claimed from the welcome bonus screen
/// over Home (owner D-124), not shown here.
///
/// * Every amount, state and count is the server's. Total Reward and its two components
///   come from `GET /v1/rewards/summary` (C-014, D-072) and are labelled rewards; milestone
///   credits are capacity credits on a flat dashed boundary, never part of Total Reward
///   and never cash (D-070, D-080).
/// * Restricted: a banner; history, rewards and commission stay available (D-076).
/// * Offline: only the Owned Things entry stays (D-071, D-099); items already on this device
///   open there.
/// * Customer Care: the extended floating button at the bottom right (C-9; screen spec
///   §8.1 item 7), collapsing to a circle while the page scrolls down and extending again
///   when it scrolls up. It needs a connection, so it is hidden offline. A red dot shows
///   while a staff reply in the user's tickets is unread, from the server (D-102). Refund
///   cases arrive with their own feature gate.
library;

import 'package:flutter/material.dart';
import 'package:flutter/rendering.dart' show ScrollDirection;
import 'package:flutter/services.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';
import 'package:material_symbols_icons/symbols.dart';

import '../../../app/routes.dart';
import '../../../core/format/display_format.dart';
import '../../../core/network/connectivity.dart';
import '../../../design/design.dart';
import '../../auth/application/session_controller.dart';
import '../../auth/data/auth_models.dart';
import '../../home/application/home_providers.dart';
import '../../shared/account_scope.dart';
import '../../shared/loading.dart';
import '../../shared/record_list.dart';
import '../../shared/screen_parts.dart';
import '../../support/application/support_providers.dart';
import '../../team/application/team_providers.dart';
import '../application/my_providers.dart';
import '../data/my_models.dart';
import 'milestones.dart';

abstract final class MyText {
  static const String restricted = 'Your account is restricted. Your history, rewards and commission stay available.';
  static const String bonusLocked = 'Locked while your account is restricted';
  static const String bonusRevoked = 'No longer usable';
  static const String rewardsNote = 'Rewards are platform credits, not cash.';
}

class MyPage extends ConsumerStatefulWidget {
  const MyPage({super.key});

  @override
  ConsumerState<MyPage> createState() => _MyPageState();
}

class _MyPageState extends ConsumerState<MyPage> {
  bool _careExtended = true;

  /// Collapses the Customer Care button while scrolling down; extends it when scrolling
  /// up or back at the top.
  bool _onScroll(ScrollNotification notification) {
    if (notification.depth != 0) return false;
    final atTop = notification.metrics.pixels <= notification.metrics.minScrollExtent;
    final bool extended;
    if (notification is UserScrollNotification) {
      extended = switch (notification.direction) {
        ScrollDirection.reverse => false,
        ScrollDirection.forward => true,
        ScrollDirection.idle => atTop || _careExtended,
      };
    } else if (notification is ScrollUpdateNotification && atTop) {
      extended = true;
    } else {
      return false;
    }
    if (extended != _careExtended) setState(() => _careExtended = extended);
    return false;
  }

  Future<void> _refresh(WidgetRef ref) async {
    await Future.wait([
      refreshAccount(ref),
      ref.read(rewardsOverviewProvider.notifier).refresh(),
      ref.read(behaviourProvider.notifier).refresh(),
      ref.read(rewardHistoryProvider.notifier).refresh(),
      ref.read(milestonesProvider.notifier).refresh(),
    ]);
  }

  @override
  Widget build(BuildContext context) {
    final offline = ref.watch(connectivityProvider) == ConnectivityStatus.offline;
    final account = ref.watch(signedInAccountProvider);
    final behaviour = ref.watch(behaviourProvider).value;
    final restricted = (account?.isRestricted ?? false) || (behaviour?.restricted ?? false);
    final side = recordSideMargin(context);
    return ClayScope(
      child: Scaffold(
        appBar: const StTabTopBar(title: 'My', messageBox: MessageBoxButton()),
        floatingActionButton: offline
            ? null
            : StExtendedFab(
                icon: Symbols.support_agent_rounded,
                label: 'Customer Care',
                extended: _careExtended,
                // The server's answer only; no dot while it is unknown (D-102).
                alert: ref.watch(replyStatusProvider).value ?? false,
                alertLabel: 'New reply',
                onPressed: () => context.push(Routes.mySupport),
              ),
        body: ReconnectRefresher(
          onReconnect: () => _refresh(ref),
          child: RefreshIndicator(
            onRefresh: () => _refresh(ref),
            child: NotificationListener<ScrollNotification>(
              onNotification: _onScroll,
              child: ListView(
                physics: const AlwaysScrollableScrollPhysics(),
                // Room under the last row so the floating button never covers Log out.
                padding: EdgeInsets.fromLTRB(side, Space.s2, side, offline ? Space.s8 : Space.s8 + _fabClearance),
                children: [
                  const OfflineBanner(),
                  if (offline) ...[
                    const _OwnedEntry(),
                    const SizedBox(height: Space.s4),
                    StOfflineState(onRetry: () => _refresh(ref)),
                  ] else ...[
                    if (account != null) AccountHeader(account: account),
                    const SizedBox(height: Space.s4),
                    if (restricted) ...[
                      StBanner(
                        family: StatusFamily.restricted,
                        icon: Symbols.lock_rounded,
                        message: MyText.restricted,
                        action: StButton.text(label: 'Details', onPressed: () => context.push(Routes.myBehaviour)),
                      ),
                      const SizedBox(height: Space.s4),
                    ],
                    const RewardsPanel(),
                    const SizedBox(height: Space.s4),
                    const _BehaviourCard(),
                    // The promotional bonus is claimed from its own screen over Home (D-124).
                    const SectionHeading('Referral milestones'),
                    const MilestoneBoxes(),
                    const SectionHeading('Library'),
                    const _OwnedEntry(),
                    const SectionHeading('Records'),
                    const _LinkGroup(
                      links: [
                        _Link(Symbols.receipt_long_rounded, 'Balance Record', Routes.myBalanceRecord),
                        _Link(Symbols.shopping_bag_rounded, 'Purchases', Routes.myPurchases),
                        _Link(Symbols.sell_rounded, 'Sales', Routes.mySales),
                        _Link(null, 'Refunds', Routes.myRefunds),
                        _Link(null, 'Reward history', Routes.myRewards),
                        _Link(null, 'Commission history', Routes.myCommissions),
                      ],
                    ),
                    const SectionHeading('Account'),
                    const _LinkGroup(
                      links: [
                        _Link(Symbols.devices_rounded, 'Security & sessions', Routes.mySessions),
                        _Link(Symbols.shield_person_rounded, 'Privacy', Routes.myPrivacy),
                        _Link(Symbols.manage_accounts_rounded, 'Account settings', Routes.myAccount),
                      ],
                    ),
                    const SectionHeading('Legal'),
                    const _LinkGroup(
                      links: [
                        _Link(Symbols.gavel_rounded, 'Terms', Routes.myTerms),
                        _Link(Symbols.policy_rounded, 'Privacy Policy', Routes.myPrivacyPolicy),
                      ],
                    ),
                    const SizedBox(height: Space.s4),
                    const LogOutRow(),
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

/// The floating button's height and its margin above the list's end.
const double _fabClearance = Sizes.buttonLarge + Space.s4;

/// The account header: avatar tile, username, UID (copy) and the last four phone digits.
class AccountHeader extends StatelessWidget {
  const AccountHeader({required this.account, super.key});

  final Account account;

  Future<void> _copyUid(BuildContext context) async {
    await Clipboard.setData(ClipboardData(text: account.publicId));
    if (context.mounted) showStSnackbar(context, 'UID copied');
  }

  @override
  Widget build(BuildContext context) {
    final colors = AppColors.of(context);
    return Row(
      children: [
        StAvatarTile(username: account.username),
        const SizedBox(width: Space.s3),
        Expanded(
          child: Semantics(
            container: true,
            header: true,
            label: '${account.username}, UID ${spellOut(account.publicId)}, Phone ending ${account.phoneLast4}',
            excludeSemantics: true,
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Text(account.username, style: AppType.titleL.copyWith(color: colors.textPrimary)),
                Text(account.publicId, style: AppType.monoId.copyWith(color: colors.textSecondary)),
                Text('•••${account.phoneLast4}', style: AppType.bodyS.copyWith(color: colors.textSecondary)),
              ],
            ),
          ),
        ),
        Semantics(
          container: true,
          button: true,
          label: 'Copy UID',
          onTap: () => _copyUid(context),
          excludeSemantics: true,
          child: SizedBox.square(
            dimension: Sizes.touch,
            child: IconButton(
              onPressed: () => _copyUid(context),
              icon: Icon(Symbols.content_copy_rounded, size: 21, color: colors.primary),
            ),
          ),
        ),
      ],
    );
  }
}

/// "Total Reward Earned Today" and "Total Reward", each with Purchase Rewards and the
/// referral commission beneath ("Today's" on the left, "Total" on the right; C-014, D-072,
/// owner wording D-124). A subtle card, never elevated.
class RewardsPanel extends ConsumerWidget {
  const RewardsPanel({super.key});

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final colors = AppColors.of(context);
    final state = ref.watch(rewardsOverviewProvider);
    final value = state.value;
    if (value == null) {
      if (state.phase == LoadPhase.failed) {
        return StCard(
          child: Row(
            children: [
              Expanded(
                child: Text("Couldn't load your rewards", style: AppType.bodyM.copyWith(color: colors.textSecondary)),
              ),
              StButton.text(label: 'Retry', onPressed: ref.read(rewardsOverviewProvider.notifier).refresh),
            ],
          ),
        );
      }
      return const DelayedSkeleton(child: SkeletonRows(count: 2));
    }
    final columns = [
      _RewardColumn(
        title: 'Total Reward Earned Today',
        commissionLabel: "Today's Referral Commission",
        totals: value.today,
      ),
      _RewardColumn(title: 'Total Reward', commissionLabel: 'Total Referral Commission', totals: value.total),
    ];
    return StCard(
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          if (stacksAtTextScale(context)) ...[
            columns[0],
            const Divider(height: Space.s6),
            columns[1],
          ] else
            IntrinsicHeight(
              child: Row(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Expanded(child: columns[0]),
                  const VerticalDivider(width: Space.s6),
                  Expanded(child: columns[1]),
                ],
              ),
            ),
          const SizedBox(height: Space.s3),
          NoteText(value.label ?? MyText.rewardsNote, style: AppType.caption.copyWith(color: colors.textTertiary)),
        ],
      ),
    );
  }
}

class _RewardColumn extends StatelessWidget {
  const _RewardColumn({required this.title, required this.commissionLabel, required this.totals});

  final String title;

  /// "Today's Referral Commission" or "Total Referral Commission" (owner wording, D-124).
  final String commissionLabel;
  final RewardTotals totals;

  @override
  Widget build(BuildContext context) {
    final colors = AppColors.of(context);
    Widget part(String label, String display) => Padding(
      padding: const EdgeInsets.only(top: Space.s1),
      child: Wrap(
        spacing: Space.s1,
        children: [
          Text('$label:', style: AppType.bodyS.copyWith(color: colors.textSecondary)),
          Text(display, style: AppType.amountS.copyWith(color: colors.credit)),
        ],
      ),
    );
    return Semantics(
      container: true,
      label:
          '$title, ${totals.totalReward.display}, platform credit. Purchase Rewards ${totals.purchaseRewards.display}. '
          '$commissionLabel ${totals.confirmedCommission.display}.',
      excludeSemantics: true,
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Text(title, style: AppType.labelM.copyWith(color: colors.textSecondary)),
          const SizedBox(height: Space.s1),
          Row(
            children: [
              CreditGlyph(color: colors.credit),
              const SizedBox(width: Space.s1),
              Flexible(
                child: Text(totals.totalReward.display, style: AppType.amountM.copyWith(color: colors.credit)),
              ),
            ],
          ),
          part('Purchase Rewards', totals.purchaseRewards.display),
          part(commissionLabel, totals.confirmedCommission.display),
        ],
      ),
    );
  }
}

class _BehaviourCard extends ConsumerWidget {
  const _BehaviourCard();

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final state = ref.watch(behaviourProvider);
    final value = state.value;
    final colors = AppColors.of(context);
    return StCard(
      onTap: () => context.push(Routes.myBehaviour),
      semanticLabel: value == null
          ? 'Behaviour points'
          : 'Behaviour points, ${value.display}${value.restricted ? ', restricted' : ''}. Opens the history',
      child: ExcludeSemantics(
        child: Row(
          children: [
            Expanded(
              child: value != null
                  ? StBehaviourMeter(display: value.display, points: value.meterPoints, restricted: value.restricted)
                  : state.phase == LoadPhase.failed
                  ? Text("Couldn't load behaviour points", style: AppType.bodyM.copyWith(color: colors.textSecondary))
                  : const DelayedSkeleton(child: StSkeleton(height: 28)),
            ),
            const SizedBox(width: Space.s2),
            const Icon(Symbols.chevron_right_rounded),
          ],
        ),
      ),
    );
  }
}

/// The promotional bonus line (D-070, D-073) on the reward history: a flat dashed
/// capacity-credit line with the server's state. MY no longer shows it (D-124).
class BonusLine extends StatelessWidget {
  const BonusLine({required this.bonus, super.key});

  final PromotionalBonus bonus;

  @override
  Widget build(BuildContext context) {
    final colors = AppColors.of(context);
    final stateText = switch (bonus.state) {
      BonusState.usable => bonus.description,
      BonusState.locked => MyText.bonusLocked,
      BonusState.revoked => MyText.bonusRevoked,
    };
    final IconData badge = switch (bonus.state) {
      BonusState.usable => Symbols.redeem_rounded,
      BonusState.locked => Symbols.lock_rounded,
      BonusState.revoked => Symbols.block_rounded,
    };
    return Semantics(
      container: true,
      label: 'Promotional bonus ${bonus.amount.display}, listing capacity credit. $stateText',
      excludeSemantics: true,
      child: CustomPaint(
        painter: DashedOutlinePainter(color: colors.borderStrong, radius: Radii.md),
        child: Padding(
          padding: const EdgeInsets.symmetric(horizontal: 14, vertical: Space.s3),
          child: Row(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              CeilingGlyph(color: colors.limitInk),
              const SizedBox(width: 2),
              Icon(badge, size: 14, color: colors.limitInk),
              const SizedBox(width: Space.s2),
              Expanded(
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    Text(
                      'Promotional bonus ${bonus.amount.display}',
                      style: AppType.titleS.copyWith(
                        color: bonus.state == BonusState.usable ? colors.limitInk : colors.textSecondary,
                      ),
                    ),
                    Text(stateText, style: AppType.bodyS.copyWith(color: colors.textSecondary)),
                  ],
                ),
              ),
            ],
          ),
        ),
      ),
    );
  }
}

class _Link {
  const _Link(this.icon, this.title, this.route);

  /// Null draws the credit glyph tile (reward and commission records).
  final IconData? icon;
  final String title;
  final String route;
}

class _LinkGroup extends StatelessWidget {
  const _LinkGroup({required this.links});

  final List<_Link> links;

  @override
  Widget build(BuildContext context) => StCard(
    padding: EdgeInsets.zero,
    child: Column(
      children: [
        for (var i = 0; i < links.length; i++) ...[
          if (i > 0) const Divider(indent: Space.s4, endIndent: Space.s4),
          StListRow(
            leading: links[i].icon == null ? const StIconTile(credit: true) : StIconTile(icon: links[i].icon),
            title: links[i].title,
            trailing: const Icon(Symbols.chevron_right_rounded),
            onTap: () => context.push(links[i].route),
          ),
        ],
      ],
    ),
  );
}

/// Log out (screen spec §8.17): a confirmation, then the session manager revokes the
/// session on the server and always clears the device (tokens and protected caches).
class LogOutRow extends ConsumerStatefulWidget {
  const LogOutRow({super.key});

  @override
  ConsumerState<LogOutRow> createState() => _LogOutRowState();
}

class _LogOutRowState extends ConsumerState<LogOutRow> {
  bool _busy = false;

  Future<void> _logOut() async {
    final confirmed = await confirmLogOut(context);
    if (!confirmed || !mounted) return;
    setState(() => _busy = true);
    await ref.read(sessionControllerProvider.notifier).signOut();
    if (mounted) setState(() => _busy = false);
  }

  @override
  Widget build(BuildContext context) {
    final colors = AppColors.of(context);
    return Semantics(
      container: true,
      button: true,
      label: 'Log out',
      onTap: _busy ? null : _logOut,
      excludeSemantics: true,
      child: Material(
        type: MaterialType.transparency,
        child: InkWell(
          onTap: _busy ? null : _logOut,
          borderRadius: Radii.input,
          child: ConstrainedBox(
            constraints: const BoxConstraints(minHeight: Sizes.touch),
            child: Padding(
              padding: const EdgeInsets.symmetric(horizontal: Space.s4, vertical: Space.s3),
              child: Row(
                children: [
                  Icon(Symbols.logout_rounded, size: Sizes.iconSm, color: colors.errorText),
                  const SizedBox(width: Space.s3),
                  Text(_busy ? 'Logging out…' : 'Log out', style: AppType.labelL.copyWith(color: colors.errorText)),
                ],
              ),
            ),
          ),
        ),
      ),
    );
  }
}

Future<bool> confirmLogOut(BuildContext context) => showStConfirmDialog(
  context,
  title: 'Log out?',
  message: 'You will need your phone number and a code to sign in again.',
  confirmLabel: 'Log out',
);

/// The Owned Things entry; it stays visible offline (D-071, D-099).
class _OwnedEntry extends StatelessWidget {
  const _OwnedEntry();

  @override
  Widget build(BuildContext context) => StCard(
    padding: EdgeInsets.zero,
    child: StListRow(
      leading: const StIconTile(icon: Symbols.inventory_2_rounded),
      title: 'Owned Things',
      subtitle: 'Your purchases, on this device',
      trailing: const Icon(Symbols.chevron_right_rounded),
      onTap: () => context.push(Routes.myOwned),
    ),
  );
}
