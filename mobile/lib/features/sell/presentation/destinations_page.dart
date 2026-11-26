/// Payment destinations (screen spec §6.5; state spec §8; D-062 item 2, D-064 item 2).
///
/// * The list (`GET /v1/payment-destinations`): up to the server's maximum, each with its
///   route icon, the seller's own name for it and the seller's own details in full (owner
///   D-155: they are the seller's own) and its status pill; "Paused for new orders" for an
///   unavailable destination. "Name" sets or changes the seller's own name for it.
/// * "Add destination" opens the form; it is disabled at the maximum.
/// * "Reactivate" (an unavailable destination) and "Remove" need a fresh step-up (§48)
///   and an idempotency key. A destination an open order uses cannot be removed: the
///   server answers `DESTINATION_IN_USE` (the list itself does not say which ones are
///   in use yet), and running orders keep their frozen instruction.
/// * Saved destinations are seller configuration only: nothing here creates an order,
///   starts a payment or talks to a payment provider.
library;

import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';
import 'package:material_symbols_icons/symbols.dart';

import '../../../app/routes.dart';
import '../../../core/network/api_failure.dart';
import '../../../core/network/connectivity.dart';
import '../../../design/design.dart';
import '../../auth/presentation/auth_widgets.dart';
import '../../auth/presentation/step_up_sheet.dart';
import '../../shared/account_scope.dart';
import '../../shared/loading.dart';
import '../../shared/screen_parts.dart';
import '../../shared/status_display.dart';
import '../application/sell_providers.dart';
import '../data/sell_models.dart';
import 'my_listings_page.dart' show popOrSell;
import 'sell_widgets.dart';

class DestinationsPage extends ConsumerStatefulWidget {
  const DestinationsPage({super.key});

  @override
  ConsumerState<DestinationsPage> createState() => _DestinationsPageState();
}

class _DestinationsPageState extends ConsumerState<DestinationsPage> {
  final ActionKey _key = ActionKey();
  String? _busyId;
  String? _error;

  Future<void> _refresh() => ref.read(destinationsProvider.notifier).refresh();

  Future<void> _add() async {
    final saved = await context.push<bool>(Routes.sellAddDestination);
    if (!mounted) return;
    await _refresh();
    if ((saved ?? false) && mounted) showStSnackbar(context, 'Payment destination saved');
  }

  Future<void> _run(PaymentDestination destination, {required bool remove}) async {
    if (remove) {
      final confirmed = await showStConfirmDialog(
        context,
        title: 'Remove this destination?',
        message: 'Listings stop offering it. Orders already running keep their payment details.',
        confirmLabel: 'Remove',
      );
      if (!confirmed || !mounted) return;
    }
    setState(() {
      _busyId = destination.destinationId;
      _error = null;
    });
    final repo = ref.read(sellRepositoryProvider);
    try {
      await runWithStepUp(
        context,
        () => remove
            ? repo.removeDestination(destination.destinationId, action: _key.next())
            : repo.reactivateDestination(destination.destinationId, action: _key.next()),
      );
      _key.settle();
      if (!mounted) return;
      setState(() => _busyId = null);
      await _refresh();
      if (mounted) showStSnackbar(context, remove ? 'Payment destination removed' : 'Payment destination reactivated');
    } on StepUpCancelled {
      if (mounted) setState(() => _busyId = null);
    } on ApiFailure catch (failure) {
      _key.settle(failure);
      if (!mounted) return;
      setState(() {
        _busyId = null;
        _error = SellText.of(failure);
      });
      if (failure.kind == ApiFailureKind.conflict || failure.kind == ApiFailureKind.notFound) await _refresh();
    }
  }

  Future<void> _rename(PaymentDestination destination) async {
    final label = await showDialog<String>(
      context: context,
      builder: (context) => _NameDialog(initial: destination.label ?? ''),
    );
    if (label == null || !mounted) return;
    setState(() {
      _busyId = destination.destinationId;
      _error = null;
    });
    try {
      await ref
          .read(sellRepositoryProvider)
          .renameDestination(destination.destinationId, label.isEmpty ? null : label, action: _key.next());
      _key.settle();
      if (!mounted) return;
      setState(() => _busyId = null);
      await _refresh();
      if (mounted) showStSnackbar(context, 'Name saved');
    } on ApiFailure catch (failure) {
      _key.settle(failure);
      if (!mounted) return;
      setState(() {
        _busyId = null;
        _error = SellText.of(failure);
      });
    }
  }

  @override
  Widget build(BuildContext context) {
    final colors = AppColors.of(context);
    final offline = ref.watch(connectivityProvider) == ConnectivityStatus.offline;
    final block = sellBlockFor(ref.watch(signedInAccountProvider));
    final state = ref.watch(destinationsProvider);
    final list = state.value;
    final failure = state.failure;
    final side = sellSideMargin(context);
    return ClayScope(
      child: Scaffold(
        appBar: StSubPageTopBar(
          title: 'Payment destinations',
          leadingIcon: Symbols.arrow_back_rounded,
          leadingLabel: 'Back',
          onLeading: () => popOrSell(context),
        ),
        body: ReconnectRefresher(
          onReconnect: _refresh,
          child: RefreshIndicator(
            onRefresh: _refresh,
            child: ListView(
              physics: const AlwaysScrollableScrollPhysics(),
              padding: EdgeInsets.fromLTRB(side, Space.s2, side, Space.s8),
              children: [
                const OfflineBanner(),
                if (block != SellBlock.none) SellBlockBanner(block: block),
                if (offline)
                  StOfflineState(onRetry: _refresh)
                else if (list == null && state.phase == LoadPhase.failed && failure != null)
                  FailureText.isOffline(failure)
                      ? StOfflineState(onRetry: _refresh)
                      : StErrorState(onRetry: _refresh, message: SellText.of(failure))
                else if (list == null)
                  const DelayedSkeleton(child: SkeletonRows(count: 2))
                else ...[
                  Para(
                    'Buyers pay you outside the app to the destination frozen on their order. '
                    'STrading never moves money for you.',
                    style: AppType.bodyM.copyWith(color: colors.textSecondary),
                  ),
                  const SizedBox(height: Space.s4),
                  if (list.items.isEmpty)
                    StStateBlock(
                      motif: SpotMotif.tag,
                      title: 'No payment destinations yet',
                      message: 'Add a bank account, UPI ID or UPI QR code so buyers can pay you.',
                      action: StButton(
                        label: 'Add destination',
                        icon: Symbols.add_rounded,
                        onPressed: block != SellBlock.none ? null : _add,
                      ),
                    ),
                  for (final destination in list.items) ...[
                    _DestinationCard(
                      destination: destination,
                      busy: _busyId == destination.destinationId,
                      enabled: _busyId == null && block == SellBlock.none,
                      onRemove: () => _run(destination, remove: true),
                      onReactivate: () => _run(destination, remove: false),
                      onRename: () => _rename(destination),
                    ),
                    const SizedBox(height: Space.s3),
                  ],
                  if (_error != null) ...[InlineError(_error!), const SizedBox(height: Space.s3)],
                  if (list.items.isNotEmpty)
                    StButton(
                      label: 'Add destination',
                      icon: Symbols.add_rounded,
                      expand: true,
                      onPressed: list.atLimit || block != SellBlock.none || _busyId != null ? null : _add,
                    ),
                  if (list.atLimit) ...[
                    const SizedBox(height: Space.s2),
                    Para(
                      'You can save up to ${list.maxDestinations}',
                      textAlign: TextAlign.center,
                      style: AppType.caption.copyWith(color: colors.textTertiary),
                    ),
                  ],
                ],
              ],
            ),
          ),
        ),
      ),
    );
  }
}

class _DestinationCard extends StatelessWidget {
  const _DestinationCard({
    required this.destination,
    required this.busy,
    required this.enabled,
    required this.onRemove,
    required this.onReactivate,
    required this.onRename,
  });

  final PaymentDestination destination;
  final bool busy;
  final bool enabled;
  final VoidCallback onRemove;
  final VoidCallback onReactivate;
  final VoidCallback onRename;

  @override
  Widget build(BuildContext context) {
    final colors = AppColors.of(context);
    final pill = destinationPill(destination);
    final identifier = destination.identifier;
    final named = destination.label != null;
    return StCard(
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          MergeSemantics(
            child: Row(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                StIconTile(icon: destinationIcon(destination.type)),
                const SizedBox(width: Space.s3),
                Expanded(
                  child: Column(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    children: [
                      Text(destination.title, style: AppType.titleS.copyWith(color: colors.textPrimary)),
                      if (named)
                        Text(destination.kindLabel, style: AppType.caption.copyWith(color: colors.textTertiary)),
                      if (identifier.isNotEmpty)
                        Text(identifier, style: AppType.monoId.copyWith(color: colors.textSecondary)),
                      const SizedBox(height: Space.s2),
                      pill.pill(),
                      if (destination.isUnavailable) ...[
                        const SizedBox(height: Space.s1),
                        Text('Paused for new orders', style: AppType.caption.copyWith(color: colors.textTertiary)),
                      ],
                    ],
                  ),
                ),
              ],
            ),
          ),
          const SizedBox(height: Space.s2),
          Wrap(
            alignment: WrapAlignment.end,
            spacing: Space.s2,
            children: [
              if (destination.isUnavailable)
                StButton.text(
                  label: 'Reactivate',
                  semanticLabel: 'Reactivate ${destination.title}',
                  loading: busy,
                  onPressed: enabled ? onReactivate : null,
                ),
              StButton.text(
                label: named ? 'Rename' : 'Add name',
                semanticLabel: 'Name ${destination.title}',
                onPressed: enabled ? onRename : null,
              ),
              StButton.text(
                label: 'Remove',
                semanticLabel: 'Remove ${destination.title}',
                loading: busy && !destination.isUnavailable,
                onPressed: enabled ? onRemove : null,
              ),
            ],
          ),
        ],
      ),
    );
  }
}

/// Asks for the seller's own name for a destination (D-155). Returns the trimmed name, an
/// empty string to remove it, or null when cancelled.
class _NameDialog extends StatefulWidget {
  const _NameDialog({required this.initial});

  final String initial;

  @override
  State<_NameDialog> createState() => _NameDialogState();
}

class _NameDialogState extends State<_NameDialog> {
  late final TextEditingController _controller = TextEditingController(text: widget.initial);

  @override
  void dispose() {
    _controller.dispose();
    super.dispose();
  }

  void _save() => Navigator.of(context).pop(_controller.text.trim().split(RegExp(r'\s+')).join(' '));

  @override
  Widget build(BuildContext context) {
    return AlertDialog(
      title: const Text('Destination name'),
      content: Column(
        mainAxisSize: MainAxisSize.min,
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          StTextField(
            label: 'Name',
            controller: _controller,
            autofocus: true,
            textCapitalization: TextCapitalization.words,
            inputFormatters: [LengthLimitingTextInputFormatter(40)],
            helper: 'For example "PhonePe QR" or "SBI account".',
          ),
        ],
      ),
      actions: [
        StButton.text(label: 'Cancel', onPressed: () => Navigator.of(context).pop()),
        StButton.text(label: 'Save', onPressed: _save),
      ],
    );
  }
}
