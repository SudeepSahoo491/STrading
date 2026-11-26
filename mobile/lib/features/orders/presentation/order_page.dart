/// One order, for its buyer or seller (UI_SPEC §6, §7; screen spec §5, §6.6; state spec §4).
///
/// * What can be done comes only from the server's `next_action`; the timeline is decoration
///   and enables nothing. "Payment Successful" is never shown: only the server's message.
/// * The payment instruction and evidence are under `FLAG_SECURE`, and the details are copied
///   through the sensitive clipboard. Owner D-155 (change request #26): the amount has its own
///   copy button, a QR can be saved to the phone's Photos, and when the buyer chose the QR
///   method the page can be screenshotted.
/// * While the server is working the screen refreshes itself, within the D-086 read limit.
library;

import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';
import 'package:http/http.dart' as http;
import 'package:material_symbols_icons/symbols.dart';

import '../../../app/routes.dart';
import '../../../core/format/display_format.dart';
import '../../../core/network/api_failure.dart';
import '../../../core/network/idempotency.dart';
import '../../../core/providers.dart';
import '../../../core/security/platform_security.dart';
import '../../../design/design.dart';
import '../../shared/active_order.dart';
import '../../shared/status_display.dart';
import '../application/order_providers.dart';
import '../data/order_models.dart';

/// Order wording (UI_SPEC §1, §6; state spec §4).
abstract final class OrderText {
  static const String lockedForYou = 'Order locked for you';
  static const String iHavePaid = 'I have paid';
  static const String howToPay = 'Pay outside this app, then come back and add your evidence.';
  static const String deductionRule =
      'If your evidence is late, your sale is frozen and 2 behaviour points are deducted at 12 hours, '
      'again at 48 hours, and every 24 hours after that.';
  static const String afterEvidenceNote =
      "Note: Your payment will be processed within a few hours. If it isn't settled in 12 hours, "
      'ask for help and our team will check it.';
  static const String notReceivedExplain = 'This is recorded for review only. It does not stop your evidence deadline.';

  /// D-119: between the deadline and the late window.
  static String lateWindowNotYet(DateTime opens, DateTime closes) =>
      'The deadline has passed. You can send late evidence from ${formatDateTime(opens)} '
      'until ${formatDateTime(closes)}. Our team checks it before the sale completes.';

  /// §6.9: the order ended, but the buyer says they paid.
  static const String paidAfterExpiry =
      'Paid but could not send your evidence in time? Tell Customer Care. The order stays ended, '
      'and STrading cannot reverse a bank transfer, but our team will look into it with the seller.';
  static const String paidAfterExpiryAction = 'I paid. Ask for help';
}

/// How often the screen re-reads the order while the server is working.
const Duration orderRefreshInterval = Duration(seconds: 15);

class OrderPage extends ConsumerStatefulWidget {
  const OrderPage({required this.orderId, super.key});

  final String orderId;

  @override
  ConsumerState<OrderPage> createState() => _OrderPageState();
}

class _OrderPageState extends ConsumerState<OrderPage> {
  Timer? _ticker;
  DateTime _now = DateTime.now();
  DateTime _lastRead = DateTime.now();
  String? _actionKey;
  bool _busy = false;
  String? _notice;

  @override
  void initState() {
    super.initState();
    _ticker = Timer.periodic(const Duration(seconds: 1), (_) => _tick());
  }

  @override
  void dispose() {
    _ticker?.cancel();
    super.dispose();
  }

  void _tick() {
    if (!mounted) return;
    setState(() => _now = DateTime.now());
    final order = ref.read(orderProvider(widget.orderId)).value;
    if (order == null) return;
    final due = _now.difference(_lastRead) >= orderRefreshInterval;
    final expired = order.nextAction == 'PAY_AND_SUBMIT_EVIDENCE' && !order.lockExpiresAt.isAfter(_now) && due;
    if ((order.waiting && due) || expired) _reload();
  }

  void _reload() {
    _lastRead = DateTime.now();
    ref.invalidate(orderProvider(widget.orderId));
    ref.invalidate(activeOrderProvider);
  }

  Future<void> _refresh() async {
    _reload();
    await ref.read(orderProvider(widget.orderId).future);
  }

  Future<void> _askForHelp() async {
    setState(() {
      _busy = true;
      _notice = null;
    });
    _actionKey ??= newIdempotencyKey();
    try {
      final message = await ref
          .read(orderRepositoryProvider)
          .requestHelp(widget.orderId, action: IdempotentAction(key: _actionKey));
      _actionKey = null;
      if (mounted) setState(() => _notice = message);
      _reload();
    } on ApiFailure catch (failure) {
      if (!failure.retryable) _actionKey = null;
      if (mounted) setState(() => _notice = FailureText.of(failure));
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  void _leave() => context.canPop() ? context.pop() : context.go(Routes.home);

  @override
  Widget build(BuildContext context) {
    final state = ref.watch(orderProvider(widget.orderId));
    final order = state.value;
    final security = ref.watch(platformSecurityProvider);
    final Widget body;
    if (order != null) {
      body = RefreshIndicator(
        onRefresh: _refresh,
        child: _OrderBody(
          order: order,
          now: _now,
          busy: _busy,
          notice: _notice,
          security: security,
          onHelp: _askForHelp,
          onChanged: _reload,
        ),
      );
    } else if (state.hasError) {
      final failure = state.error;
      body = failure is ApiFailure && FailureText.isOffline(failure)
          ? StOfflineState(onRetry: _reload)
          : StErrorState(
              onRetry: _reload,
              message: failure is ApiFailure ? FailureText.of(failure) : FailureText.generic,
            );
    } else {
      body = const Center(child: CircularProgressIndicator());
    }
    final page = ClayScope(
      child: Scaffold(
        appBar: StSubPageTopBar(
          title: 'Order',
          leadingIcon: Symbols.arrow_back_rounded,
          leadingLabel: 'Back',
          onLeading: _leave,
        ),
        body: body,
        bottomNavigationBar: order == null ? null : _StickyAction(order: order),
      ),
    );
    // D-155: with the QR method the buyer may screenshot the page to pay from it.
    final instruction = order?.instruction;
    final sensitive = (instruction?.canPay ?? false) && order?.paymentRoute != 'QR';
    return sensitive ? SecureScreen(security: security, child: page) : page;
  }
}

class _StickyAction extends StatelessWidget {
  const _StickyAction({required this.order});

  final OrderDetail order;

  @override
  Widget build(BuildContext context) {
    final Widget? button = switch (order.nextAction) {
      'PAY_AND_SUBMIT_EVIDENCE' => StButton(
        label: OrderText.iHavePaid,
        expand: true,
        onPressed: () => context.push(Routes.orderEvidence(order.orderId)),
      ),
      'SUBMIT_EVIDENCE' => StButton(
        label: 'Submit evidence',
        expand: true,
        onPressed: () => context.push(Routes.orderEvidence(order.orderId)),
      ),
      'PAY_REMAINING_AMOUNT' when order.reviewCaseId != null => StButton(
        label: 'Add evidence of the remaining payment',
        expand: true,
        onPressed: () => context.push(Routes.orderAdditionalEvidence(order.orderId, order.reviewCaseId!)),
      ),
      'SUBMIT_ADDITIONAL_EVIDENCE' when order.reviewCaseId != null => StButton(
        label: 'Add evidence',
        expand: true,
        onPressed: () => context.push(Routes.orderAdditionalEvidence(order.orderId, order.reviewCaseId!)),
      ),
      'OPEN_OWNED_ITEM' => StButton(
        label: 'Open in Owned Things',
        expand: true,
        onPressed: () => context.go(Routes.myOwned),
      ),
      _ => null,
    };
    if (button == null) return const SizedBox.shrink();
    return StStickyActionBar(children: [button]);
  }
}

const Set<String> _closed = {'COMPLETED', 'REJECTED', 'EXPIRED', 'CANCELLED'};

class _OrderBody extends StatelessWidget {
  const _OrderBody({
    required this.order,
    required this.now,
    required this.busy,
    required this.notice,
    required this.security,
    required this.onHelp,
    required this.onChanged,
  });

  final OrderDetail order;
  final DateTime now;
  final bool busy;
  final String? notice;
  final PlatformSecurity security;
  final VoidCallback onHelp;
  final VoidCallback onChanged;

  @override
  Widget build(BuildContext context) {
    final colors = AppColors.of(context);
    final reduced = MediaQuery.disableAnimationsOf(context);
    final side = Space.pageMargin(MediaQuery.sizeOf(context).width);
    final action = order.nextAction;
    final paying = action == 'PAY_AND_SUBMIT_EVIDENCE';
    final remaining = order.lockExpiresAt.difference(now);
    final instruction = order.instruction;
    return ListView(
      physics: const AlwaysScrollableScrollPhysics(),
      padding: EdgeInsets.fromLTRB(side, Space.s2, side, Space.s8),
      children: [
        if (paying) ...[
          StCountdown(
            remaining: remaining,
            total: order.lockExpiresAt.difference(order.createdAt),
            label: OrderText.lockedForYou,
          ),
          const SizedBox(height: Space.s4),
        ],
        Text(order.title, style: AppType.titleL.copyWith(color: colors.textPrimary)),
        const SizedBox(height: Space.s1),
        StCopyField(label: 'Order ID', value: order.orderId, copy: security.copySensitive),
        const SizedBox(height: Space.s3),
        Align(
          alignment: Alignment.centerLeft,
          child: orderStatusPill(order.status, buyer: order.isBuyer, reducedMotion: reduced).pill(),
        ),
        if (order.message.isNotEmpty) ...[
          const SizedBox(height: Space.s2),
          Text(order.message, style: AppType.bodyL.copyWith(color: colors.textPrimary)),
        ],
        if (notice != null) ...[
          const SizedBox(height: Space.s3),
          StBanner(family: StatusFamily.info, icon: Symbols.info_rounded, message: notice!),
        ],
        const SizedBox(height: Space.s4),
        _AmountBlock(order: order, paying: paying),
        if (order.outstandingPenalty != null) ...[
          const SizedBox(height: Space.s4),
          _PenaltyPanel(penalty: order.outstandingPenalty!),
        ],
        if (instruction != null && instruction.canPay) ...[
          const SizedBox(height: Space.s4),
          _InstructionPanel(
            instruction: instruction,
            security: security,
            amountPaise: (order.paymentShortfall ?? order.amount).amountPaise,
            orderId: order.orderId,
          ),
        ],
        const SizedBox(height: Space.s4),
        _NextActionPanel(order: order, now: now, busy: busy, onHelp: onHelp, onChanged: onChanged),
        if (order.isBuyer && order.buyerEvidenceStatus != 'NONE' && !_closed.contains(order.status)) ...[
          const SizedBox(height: Space.s3),
          const StBanner(
            family: StatusFamily.info,
            icon: Symbols.schedule_rounded,
            message: OrderText.afterEvidenceNote,
          ),
          // The held path has its own button; this is the waiting one (the seller has not answered).
          if (order.nextAction != 'REQUEST_HELP')
            Align(
              alignment: Alignment.centerLeft,
              child: StButton.text(
                label: 'Ask for help',
                onPressed: () => context.push(Routes.mySupportNewFor(order.orderId)),
              ),
            ),
        ],
        const SizedBox(height: Space.s4),
        _Timeline(order: order),
        if (order.isBuyer && order.pending.any) ...[const SizedBox(height: Space.s4), _PendingPanel(order: order)],
        if (order.settlementStatus != null) ...[
          const SizedBox(height: Space.s3),
          Text(
            'Settlement: ${_humanize(order.settlementStatus!)}',
            style: AppType.bodyS.copyWith(color: colors.textSecondary),
          ),
        ],
        const SizedBox(height: Space.s2),
        Text('Ordered ${formatDate(order.createdAt)}', style: AppType.caption.copyWith(color: colors.textTertiary)),
        if (paying) ...[
          const SizedBox(height: Space.s5),
          StButton.text(
            label: 'Cancel order',
            onPressed: () => showCancelOrderSheet(context, order.orderId, onDone: onChanged),
          ),
        ],
        if (order.isBuyer && (order.status == 'EXPIRED' || order.status == 'CANCELLED')) ...[
          const SizedBox(height: Space.s4),
          Text(OrderText.paidAfterExpiry, style: AppType.bodyS.copyWith(color: colors.textSecondary)),
          Align(
            alignment: Alignment.centerLeft,
            child: StButton.text(
              label: OrderText.paidAfterExpiryAction,
              onPressed: () => context.push(Routes.mySupportNewFor(order.orderId)),
            ),
          ),
        ],
        if (order.status == 'REJECTED') ...[
          const SizedBox(height: Space.s4),
          StButton.secondary(
            label: 'Contact support',
            expand: true,
            onPressed: () => context.push(Routes.mySupportNew),
          ),
        ],
      ],
    );
  }
}

String _humanize(String code) {
  final words = code.toLowerCase().replaceAll('_', ' ');
  return words.isEmpty ? code : '${words[0].toUpperCase()}${words.substring(1)}';
}

class _AmountBlock extends StatelessWidget {
  const _AmountBlock({required this.order, required this.paying});

  final OrderDetail order;
  final bool paying;

  @override
  Widget build(BuildContext context) {
    final shortfall = order.paymentShortfall;
    return StCard(
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          MoneyAmount(
            display: shortfall?.display ?? order.amount.display,
            size: paying || shortfall != null ? AmountSize.xl : AmountSize.l,
            payable: paying || shortfall != null,
            label: shortfall != null ? 'Pay the remaining amount' : (paying ? 'Pay exactly' : 'Amount'),
          ),
          if (order.purchaseReward != null) ...[
            const SizedBox(height: Space.s3),
            CreditAmount(
              display: order.purchaseReward!.display,
              label: 'Purchase Reward',
              pending: order.status != 'COMPLETED',
              pendingText: 'Pending until verified',
            ),
          ],
          if (order.sellerBonus != null) ...[
            const SizedBox(height: Space.s3),
            CreditAmount(
              display: order.sellerBonus!.display,
              label: 'Sale reward',
              pending: order.status != 'COMPLETED',
              pendingText: 'Pending until verified',
            ),
          ],
        ],
      ),
    );
  }
}

class _PenaltyPanel extends StatelessWidget {
  const _PenaltyPanel({required this.penalty});

  final OutstandingPenalty penalty;

  @override
  Widget build(BuildContext context) {
    final colors = AppColors.of(context);
    return StCard(
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          MoneyAmount(display: penalty.payableToSeller.display, size: AmountSize.m, label: 'Payable to seller'),
          const SizedBox(height: Space.s2),
          MoneyAmount(display: penalty.penalty.display, size: AmountSize.m, label: 'Outstanding account penalty'),
          const SizedBox(height: Space.s2),
          MoneyAmount(display: penalty.totalObligation.display, size: AmountSize.m, label: 'Total obligation'),
          const SizedBox(height: Space.s2),
          Text(penalty.note, style: AppType.bodyS.copyWith(color: colors.textSecondary)),
        ],
      ),
    );
  }
}

/// The amount as a UPI app expects it: rupees, with paise only when there are any.
String upiAmount(int paise) {
  final rupees = paise ~/ 100;
  final rest = paise % 100;
  return rest == 0 ? '$rupees' : '$rupees.${rest.toString().padLeft(2, '0')}';
}

class _InstructionPanel extends StatelessWidget {
  const _InstructionPanel({
    required this.instruction,
    required this.security,
    required this.amountPaise,
    required this.orderId,
  });

  final PaymentInstruction instruction;
  final PlatformSecurity security;
  final int amountPaise;
  final String orderId;

  @override
  Widget build(BuildContext context) {
    final colors = AppColors.of(context);
    final copy = security.copySensitive;
    final name = instruction.beneficiaryName;
    final account = instruction.accountNumber;
    final ifsc = instruction.ifsc;
    final upi = instruction.upiVpa;
    final qr = instruction.qrUrl;
    return StCard(
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          Text('Payment details', style: AppType.titleS.copyWith(color: colors.textPrimary)),
          const SizedBox(height: Space.s3),
          StCopyField(label: 'Amount to pay', value: upiAmount(amountPaise), copy: copy),
          _gap,
          if (name != null) ...[
            StCopyField(label: 'Beneficiary name', value: name, monospace: false, copy: copy),
            _gap,
          ],
          if (account != null) ...[StCopyField(label: 'Account number', value: account, copy: copy), _gap],
          if (ifsc != null) ...[StCopyField(label: 'IFSC', value: ifsc, copy: copy), _gap],
          if (qr != null) ...[
            Center(
              child: ClipRRect(
                borderRadius: BorderRadius.circular(12),
                child: Image.network(
                  qr,
                  width: 220,
                  height: 220,
                  fit: BoxFit.contain,
                  semanticLabel: 'Payment QR code',
                  errorBuilder: (_, _, _) => Text(
                    "The QR code can't be shown. Use the UPI ID, or refresh this order.",
                    style: AppType.bodyS.copyWith(color: colors.textSecondary),
                  ),
                ),
              ),
            ),
            const SizedBox(height: Space.s2),
            Center(
              child: _SaveQrButton(url: qr, orderId: orderId, security: security),
            ),
            _gap,
          ],
          if (upi != null) ...[StCopyField(label: 'UPI ID', value: upi, copy: copy), _gap],
          StBanner(family: StatusFamily.warning, icon: Symbols.warning_rounded, message: instruction.note),
          const SizedBox(height: Space.s2),
          Text(OrderText.howToPay, style: AppType.bodyS.copyWith(color: colors.textSecondary)),
        ],
      ),
    );
  }

  static const Widget _gap = SizedBox(height: Space.s2);
}

/// "Save QR to phone" (D-155): downloads the order's QR image through its short-lived link and
/// saves it to Pictures/STrading, so the buyer can choose it from the gallery in a UPI app.
class _SaveQrButton extends StatefulWidget {
  const _SaveQrButton({required this.url, required this.orderId, required this.security});

  final String url;
  final String orderId;
  final PlatformSecurity security;

  @override
  State<_SaveQrButton> createState() => _SaveQrButtonState();
}

class _SaveQrButtonState extends State<_SaveQrButton> {
  static const int _maxBytes = 8 * 1024 * 1024;
  bool _busy = false;

  Future<void> _save() async {
    setState(() => _busy = true);
    var saved = false;
    try {
      final response = await http.get(Uri.parse(widget.url)).timeout(const Duration(seconds: 30));
      final type = (response.headers['content-type'] ?? '').split(';').first.trim().toLowerCase();
      final mime = type == 'image/jpeg' || type == 'image/jpg' ? 'image/jpeg' : 'image/png';
      if (response.statusCode == 200 && response.bodyBytes.isNotEmpty && response.bodyBytes.length <= _maxBytes) {
        final name = 'STrading-QR-${widget.orderId.replaceAll(RegExp('[^A-Za-z0-9-]'), '')}';
        saved = await widget.security.saveImage(response.bodyBytes, name: name, mime: mime);
      }
    } on Exception {
      saved = false;
    }
    if (!mounted) return;
    setState(() => _busy = false);
    showStSnackbar(
      context,
      saved
          ? 'QR saved to your Photos (Pictures/STrading). Choose it from the gallery in your UPI app.'
          : "The QR couldn't be saved. Refresh this order and try again.",
    );
  }

  @override
  Widget build(BuildContext context) => StButton.text(
    label: 'Save QR to phone',
    icon: Symbols.download_rounded,
    loading: _busy,
    onPressed: _busy ? null : _save,
  );
}

class _NextActionPanel extends ConsumerWidget {
  const _NextActionPanel({
    required this.order,
    required this.now,
    required this.busy,
    required this.onHelp,
    required this.onChanged,
  });

  final OrderDetail order;
  final DateTime now;
  final bool busy;
  final VoidCallback onHelp;
  final VoidCallback onChanged;

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final colors = AppColors.of(context);
    switch (order.nextAction) {
      case 'WAIT_FOR_EVIDENCE_CHECK':
        return const StBanner(
          family: StatusFamily.info,
          icon: Symbols.progress_activity_rounded,
          message: 'Checking your evidence',
        );
      case 'WAIT_FOR_BUYER':
        return const StBanner(
          family: StatusFamily.info,
          icon: Symbols.schedule_rounded,
          message: "Waiting for the buyer's payment evidence",
        );
      case 'WAIT_FOR_LATE_WINDOW' when order.sellerLateWindow != null:
        final late = order.sellerLateWindow!;
        return StBanner(
          family: StatusFamily.warning,
          icon: Symbols.schedule_rounded,
          message: OrderText.lateWindowNotYet(late.opensAt, late.closesAt),
        );
      case 'SUBMIT_EVIDENCE':
        final deadline = order.sellerEvidenceDeadline;
        final late = order.sellerLateWindow;
        return Column(
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            if (late != null && late.state == 'LATE') ...[
              Text(
                'Send your late evidence before ${formatDateTime(late.closesAt)}',
                style: AppType.titleS.copyWith(color: colors.textPrimary),
              ),
              const SizedBox(height: Space.s1),
              StBanner(family: StatusFamily.info, icon: Symbols.info_rounded, message: late.note),
              const SizedBox(height: Space.s2),
            ],
            if (deadline != null) ...[
              Text(
                'Add your evidence before ${formatDateTime(deadline)}',
                style: AppType.titleS.copyWith(color: colors.textPrimary),
              ),
              const SizedBox(height: Space.s1),
            ],
            const StBanner(
              family: StatusFamily.warning,
              icon: Symbols.warning_rounded,
              message: OrderText.deductionRule,
            ),
            const SizedBox(height: Space.s2),
            StButton.text(
              label: 'Payment not received',
              onPressed: () => showNotReceivedSheet(context, order.orderId, onDone: onChanged),
            ),
          ],
        );
      case 'SUBMIT_ADDITIONAL_EVIDENCE':
        return StBanner(
          family: StatusFamily.info,
          icon: Symbols.upload_file_rounded,
          message: order.reviewRequest ?? 'Additional evidence requested',
        );
      case 'REQUEST_HELP':
        return Column(
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            StButton.secondary(label: 'Ask for help', expand: true, loading: busy, onPressed: busy ? null : onHelp),
          ],
        );
      default:
        return const SizedBox.shrink();
    }
  }
}

class _Timeline extends StatelessWidget {
  const _Timeline({required this.order});

  final OrderDetail order;

  static const Set<String> _ended = {'REJECTED', 'EXPIRED', 'CANCELLED'};

  TimelineNodeState _evidence(String status) => switch (status) {
    'ACCEPTED' => TimelineNodeState.done,
    'SUBMITTED' => TimelineNodeState.current,
    'REJECTED' => TimelineNodeState.error,
    _ => TimelineNodeState.upcoming,
  };

  @override
  Widget build(BuildContext context) {
    final completed = order.status == 'COMPLETED';
    final verifying = order.status == 'VERIFYING' || order.status == 'UNDER_REVIEW';
    final buyerStep = _evidence(order.buyerEvidenceStatus);
    final sellerStep = _evidence(order.sellerEvidenceStatus);
    final steps = <(String, TimelineNodeState)>[
      if (order.isBuyer) ('Order locked', TimelineNodeState.done),
      (order.isBuyer ? 'Your payment details' : "Buyer's payment evidence", buyerStep),
      // Owner, D-121: the buyer never sees the seller's evidence; that stays on the server.
      if (!order.isBuyer) ('Your evidence', sellerStep),
      (
        'Verification',
        completed ? TimelineNodeState.done : (verifying ? TimelineNodeState.current : TimelineNodeState.upcoming),
      ),
      ('Completed', completed ? TimelineNodeState.done : TimelineNodeState.upcoming),
    ];
    return StCard(
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          for (var i = 0; i < steps.length; i++)
            StTimelineItem(
              title: steps[i].$1,
              state: _ended.contains(order.status) && steps[i].$2 == TimelineNodeState.upcoming
                  ? TimelineNodeState.terminal
                  : steps[i].$2,
              isLast: i == steps.length - 1,
            ),
        ],
      ),
    );
  }
}

class _PendingPanel extends StatelessWidget {
  const _PendingPanel({required this.order});

  final OrderDetail order;

  @override
  Widget build(BuildContext context) {
    final colors = AppColors.of(context);
    final pending = order.pending;
    final rows = [
      if (pending.productAccess) 'Product access',
      if (pending.licence) 'Licence',
      if (pending.reward) 'Reward',
      if (pending.resaleCapacity) 'Resale capacity',
    ];
    return StCard(
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Text('Pending until verification', style: AppType.titleS.copyWith(color: colors.textPrimary)),
          const SizedBox(height: Space.s2),
          for (final row in rows) Text(row, style: AppType.bodyM.copyWith(color: colors.textSecondary)),
        ],
      ),
    );
  }
}

Future<void> showCancelOrderSheet(BuildContext context, String orderId, {required VoidCallback onDone}) =>
    showStBottomSheet<void>(
      context,
      title: 'Cancel order',
      builder: (_) => _CancelContent(orderId: orderId, onDone: onDone),
    );

class _CancelContent extends ConsumerStatefulWidget {
  const _CancelContent({required this.orderId, required this.onDone});

  final String orderId;
  final VoidCallback onDone;

  @override
  ConsumerState<_CancelContent> createState() => _CancelContentState();
}

class _CancelContentState extends ConsumerState<_CancelContent> {
  static const Map<String, String> _reasons = {
    'DESTINATION_NOT_WORKING': 'Payment details not working',
    'CHANGED_MIND': 'I changed my mind',
    'OTHER': 'Other',
  };

  String? _reason;
  bool _busy = false;
  String? _error;
  String? _key;

  Future<void> _cancel() async {
    setState(() {
      _busy = true;
      _error = null;
    });
    _key ??= newIdempotencyKey();
    try {
      await ref
          .read(orderRepositoryProvider)
          .cancel(
            widget.orderId,
            reasonCode: _reason!,
            action: IdempotentAction(key: _key),
          );
      widget.onDone();
      if (mounted) Navigator.of(context).pop();
    } on ApiFailure catch (failure) {
      if (!failure.retryable) _key = null;
      if (mounted) {
        setState(() {
          _busy = false;
          _error = FailureText.of(failure);
        });
      }
    }
  }

  @override
  Widget build(BuildContext context) {
    final colors = AppColors.of(context);
    return ClayScope(
      child: Column(
        mainAxisSize: MainAxisSize.min,
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          Text(
            'Only cancel if you have not paid. The listing goes back on sale.',
            style: AppType.bodyM.copyWith(color: colors.textSecondary),
          ),
          const SizedBox(height: Space.s3),
          for (final entry in _reasons.entries)
            StRadioRow(
              label: entry.value,
              selected: _reason == entry.key,
              onTap: _busy ? null : () => setState(() => _reason = entry.key),
            ),
          if (_error != null) ...[
            const SizedBox(height: Space.s3),
            StBanner(family: StatusFamily.error, icon: Symbols.error_rounded, message: _error!),
          ],
          const SizedBox(height: Space.s4),
          StButton(
            label: 'Cancel order',
            variant: StButtonVariant.destructive,
            expand: true,
            loading: _busy,
            onPressed: _reason == null || _busy ? null : _cancel,
          ),
          const SizedBox(height: Space.s2),
          StButton.text(label: 'Keep order', onPressed: _busy ? null : () => Navigator.of(context).pop()),
        ],
      ),
    );
  }
}

Future<void> showNotReceivedSheet(BuildContext context, String orderId, {required VoidCallback onDone}) =>
    showStBottomSheet<void>(
      context,
      title: 'Payment not received',
      builder: (_) => _NotReceivedContent(orderId: orderId, onDone: onDone),
    );

class _NotReceivedContent extends ConsumerStatefulWidget {
  const _NotReceivedContent({required this.orderId, required this.onDone});

  final String orderId;
  final VoidCallback onDone;

  @override
  ConsumerState<_NotReceivedContent> createState() => _NotReceivedContentState();
}

class _NotReceivedContentState extends ConsumerState<_NotReceivedContent> {
  bool _busy = false;
  String? _error;
  String? _key;

  Future<void> _send() async {
    setState(() {
      _busy = true;
      _error = null;
    });
    _key ??= newIdempotencyKey();
    try {
      await ref.read(orderRepositoryProvider).paymentNotReceived(widget.orderId, action: IdempotentAction(key: _key));
      widget.onDone();
      if (mounted) Navigator.of(context).pop();
    } on ApiFailure catch (failure) {
      if (!failure.retryable) _key = null;
      if (mounted) {
        setState(() {
          _busy = false;
          _error = FailureText.of(failure);
        });
      }
    }
  }

  @override
  Widget build(BuildContext context) {
    final colors = AppColors.of(context);
    return ClayScope(
      child: Column(
        mainAxisSize: MainAxisSize.min,
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          Text(OrderText.notReceivedExplain, style: AppType.bodyM.copyWith(color: colors.textSecondary)),
          if (_error != null) ...[
            const SizedBox(height: Space.s3),
            StBanner(family: StatusFamily.error, icon: Symbols.error_rounded, message: _error!),
          ],
          const SizedBox(height: Space.s4),
          StButton.secondary(
            label: 'Report payment not received',
            expand: true,
            loading: _busy,
            onPressed: _busy ? null : _send,
          ),
          const SizedBox(height: Space.s2),
          StButton.text(label: 'Close', onPressed: _busy ? null : () => Navigator.of(context).pop()),
        ],
      ),
    );
  }
}
