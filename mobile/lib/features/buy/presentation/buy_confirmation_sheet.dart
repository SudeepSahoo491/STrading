/// The Buy confirmation sheet (screen spec §4.5).
///
/// It shows the product, the actual price (money), the Purchase Reward as platform credit that
/// stays pending until the purchase is verified, the mandatory disclaimer and the licence. The
/// buyer chooses one of the methods the server offers for this listing, and "Continue to payment"
/// sends only the listing and the route (D-110). The server locks the listing for one buyer, picks
/// the healthy destination itself and freezes it. If it answers that the listing was just taken
/// ("Order already locked.") or the route has gone, nothing is created, no other method is ever
/// chosen on the buyer's behalf, and the choices are refreshed so the buyer decides again.
library;

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';
import 'package:material_symbols_icons/symbols.dart';

import '../../../app/routes.dart';
import '../../../core/network/api_failure.dart';
import '../../../core/network/idempotency.dart';
import '../../../design/design.dart';
import '../../orders/application/order_providers.dart';
import '../../shared/active_order.dart';
import '../../shared/status_display.dart';
import '../application/buy_providers.dart';
import '../data/buy_models.dart';
import '../domain/product_type.dart';

Future<void> showBuyConfirmationSheet(BuildContext context, {required PublicListing listing}) =>
    showStBottomSheet<void>(
      context,
      title: 'Confirm purchase',
      builder: (_) => BuyConfirmationContent(listing: listing),
    );

/// A route's name for the buyer.
String routeLabel(String route) => switch (route) {
  'BANK' => 'Bank Transfer',
  'UPI' => 'UPI ID',
  'QR' => 'Scan QR Code',
  _ => route,
};

String _routeHint(String route) => switch (route) {
  'BANK' => "Pay to the seller's bank account from your banking app",
  'UPI' => "Pay to the seller's UPI ID from any UPI app",
  'QR' => "Scan the seller's QR code from any UPI app",
  _ => '',
};

IconData _routeIcon(String route) => switch (route) {
  'BANK' => Symbols.account_balance_rounded,
  'UPI' => Symbols.alternate_email_rounded,
  'QR' => Symbols.qr_code_2_rounded,
  _ => Symbols.payments_rounded,
};

class BuyConfirmationContent extends ConsumerStatefulWidget {
  const BuyConfirmationContent({required this.listing, super.key});

  final PublicListing listing;

  @override
  ConsumerState<BuyConfirmationContent> createState() => _BuyConfirmationContentState();
}

class _BuyConfirmationContentState extends ConsumerState<BuyConfirmationContent> {
  late List<String> _routes = widget.listing.paymentRoutes;
  late String? _route = _routes.length == 1 ? _routes.first : null;
  bool _busy = false;
  String? _error;
  bool _locked = false;
  String? _key;

  Future<void> _lockOrder() async {
    setState(() {
      _busy = true;
      _error = null;
    });
    _key ??= newIdempotencyKey();
    final router = GoRouter.of(context);
    final navigator = Navigator.of(context);
    try {
      final order = await ref
          .read(orderRepositoryProvider)
          .create(
            listingId: widget.listing.listingId,
            paymentRoute: _route!,
            action: IdempotentAction(key: _key),
          );
      ref
        ..invalidate(discoveryProvider)
        ..invalidate(activeOrderProvider);
      navigator.pop();
      await router.push(Routes.order(order.orderId));
    } on ApiFailure catch (failure) {
      if (!failure.retryable) _key = null;
      if (failure.code == orderAlreadyLockedCode) ref.invalidate(discoveryProvider);
      if (failure.code == 'PAYMENT_ROUTE_UNAVAILABLE') await _refreshRoutes();
      if (mounted) {
        setState(() {
          _busy = false;
          _locked = failure.code == orderAlreadyLockedCode;
          _error = FailureText.of(failure);
        });
      }
    }
  }

  /// The chosen route has gone: show what is on offer now and let the buyer decide again.
  Future<void> _refreshRoutes() async {
    try {
      final fresh = await ref.read(buyRepositoryProvider).listing(widget.listing.listingId);
      if (fresh is PublicListing && mounted) {
        setState(() {
          _routes = fresh.paymentRoutes;
          _route = null;
        });
      }
    } on ApiFailure {
      if (mounted) setState(() => _route = null);
    }
  }

  @override
  Widget build(BuildContext context) {
    final colors = AppColors.of(context);
    final listing = widget.listing;
    final routes = _routes;
    return ClayScope(
      child: Flexible(
        child: SingleChildScrollView(
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              Text(listing.title, style: AppType.titleM.copyWith(color: colors.textPrimary)),
              Text(
                productTypeDisplay(listing.productType).label,
                style: AppType.bodyS.copyWith(color: colors.textSecondary),
              ),
              const SizedBox(height: Space.s4),
              MoneyAmount(display: listing.price.display, size: AmountSize.l, label: 'Price'),
              const SizedBox(height: Space.s4),
              CreditAmount(
                display: listing.purchaseReward.label,
                label: 'Purchase Reward',
                pending: true,
                pendingText: 'Pending until verified',
              ),
              const SizedBox(height: Space.s1),
              Text(StRewardCard.note, style: AppType.caption.copyWith(color: colors.textTertiary)),
              const SizedBox(height: Space.s2),
              Text(listing.rewardDisclaimer, style: AppType.bodyS.copyWith(color: colors.textSecondary)),
              const SizedBox(height: Space.s3),
              Text('Licence: ${listing.licence.typeName}', style: AppType.bodyM.copyWith(color: colors.textPrimary)),
              const SizedBox(height: Space.s4),
              Semantics(
                header: true,
                child: Text('Choose how to pay', style: AppType.titleS.copyWith(color: colors.textPrimary)),
              ),
              const SizedBox(height: Space.s2),
              if (routes.isEmpty)
                Text(
                  'This seller has no way to pay right now.',
                  style: AppType.bodyS.copyWith(color: colors.textSecondary),
                ),
              for (final route in routes)
                Padding(
                  padding: const EdgeInsets.only(bottom: Space.s2),
                  child: StSelectCard(
                    title: routeLabel(route),
                    description: _routeHint(route),
                    icon: _routeIcon(route),
                    selected: _route == route,
                    onTap: _busy || _locked ? null : () => setState(() => _route = route),
                  ),
                ),
              if (_error != null) ...[
                const SizedBox(height: Space.s4),
                StBanner(family: StatusFamily.info, icon: Symbols.lock_clock_rounded, message: _error!),
              ],
              const SizedBox(height: Space.s5),
              StButton(
                label: 'Continue to payment',
                expand: true,
                loading: _busy,
                onPressed: _route == null || _busy || _locked ? null : _lockOrder,
              ),
              const SizedBox(height: Space.s2),
              StButton.text(
                label: _locked ? 'Close' : 'Cancel',
                onPressed: _busy ? null : () => Navigator.of(context).pop(),
              ),
            ],
          ),
        ),
      ),
    );
  }
}
