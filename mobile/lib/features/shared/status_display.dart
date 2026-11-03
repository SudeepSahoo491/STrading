/// Status pills for orders and listings (state spec §4.1, §5; design system §3.6) and
/// user-safe wording for failures (state spec §12). The backend decides every status;
/// these tables only choose the words, family and icon. An unknown status keeps the
/// server's code in a neutral pill rather than being guessed.
library;

import 'package:flutter/widgets.dart';
import 'package:material_symbols_icons/symbols.dart';

import '../../core/network/api_failure.dart';
import '../../design/design.dart';

class PillSpec {
  const PillSpec(this.label, this.family, this.icon);

  final String label;
  final StatusFamily family;
  final IconData icon;

  StStatusPill pill() => StStatusPill(family: family, label: label, icon: icon);
}

String _humanize(String code) {
  final words = code.toLowerCase().replaceAll('_', ' ').trim();
  return words.isEmpty ? 'Unknown' : '${words[0].toUpperCase()}${words.substring(1)}';
}

/// The order status pill (state spec §4.1). [reducedMotion] swaps the verifying icon
/// for its static form. A buyer never sees the seller's evidence (owner, D-121): for them
/// the seller's step reads as the payment being checked.
PillSpec orderStatusPill(String status, {required bool buyer, bool reducedMotion = false}) => switch (status) {
  'AWAITING_BUYER_EVIDENCE' => const PillSpec('Order locked', StatusFamily.info, Symbols.lock_clock_rounded),
  'AWAITING_SELLER_EVIDENCE' when buyer => const PillSpec(
    'Payment being checked',
    StatusFamily.info,
    Symbols.hourglass_top_rounded,
  ),
  'AWAITING_SELLER_EVIDENCE' => const PillSpec('Add your evidence', StatusFamily.warning, Symbols.schedule_rounded),
  'VERIFYING' => PillSpec(
    'Verifying',
    StatusFamily.info,
    reducedMotion ? Symbols.hourglass_top_rounded : Symbols.progress_activity_rounded,
  ),
  'UNDER_REVIEW' => const PillSpec('Under review', StatusFamily.info, Symbols.policy_rounded),
  'VERIFIED' => const PillSpec('Verified', StatusFamily.verified, Symbols.check_circle_rounded),
  'COMPLETED' => const PillSpec('Completed', StatusFamily.verified, Symbols.check_circle_rounded),
  'REJECTED' => const PillSpec('Not verified', StatusFamily.error, Symbols.cancel_rounded),
  'EXPIRED' => const PillSpec('Expired', StatusFamily.neutral, Symbols.hourglass_disabled_rounded),
  'CANCELLED' => const PillSpec('Cancelled', StatusFamily.neutral, Symbols.block_rounded),
  'FROZEN' => const PillSpec('On hold', StatusFamily.frozen, Symbols.ac_unit_rounded),
  _ => PillSpec(_humanize(status), StatusFamily.neutral, Symbols.info_rounded),
};

/// The listing status pill (state spec §5; the listing states of D-049).
PillSpec listingStatusPill(String status) => switch (status) {
  'DRAFT' => const PillSpec('Draft', StatusFamily.neutral, Symbols.edit_note_rounded),
  'PENDING_CONTROLS' => const PillSpec('Awaiting checks', StatusFamily.warning, Symbols.pending_actions_rounded),
  'PUBLISHED' => const PillSpec('Published', StatusFamily.verified, Symbols.storefront_rounded),
  'LOCKED' => const PillSpec('Order locked', StatusFamily.info, Symbols.lock_clock_rounded),
  'SOLD' => const PillSpec('Sold', StatusFamily.verified, Symbols.sell_rounded),
  'CANCELLED' => const PillSpec('Cancelled', StatusFamily.neutral, Symbols.block_rounded),
  'FROZEN' => const PillSpec('Frozen', StatusFamily.frozen, Symbols.ac_unit_rounded),
  'REMOVED' => const PillSpec('Removed', StatusFamily.error, Symbols.delete_forever_rounded),
  _ => PillSpec(_humanize(status), StatusFamily.neutral, Symbols.info_rounded),
};

/// The server's answer for a listing another buyer has locked (owner, D-109).
const String orderAlreadyLockedCode = 'ORDER_ALREADY_LOCKED';

/// User-facing texts shared by HOME and BUY (UI_SPEC §2; state spec §2, §12).
abstract final class FailureText {
  static const String offline = "You're offline. Check your connection and try again.";
  static const String generic = 'Something went wrong. Try again.';
  static const String notAvailable = "This item isn't available";
  static const String tooManyLater = 'Too many attempts, try again later.';
  static const String maintenance = 'STrading is under maintenance. Please try again later.';

  /// "Too many attempts, try again in N min" (UI_SPEC §2), rounded up to a minute.
  static String tooManyIn(Duration remaining) {
    final minutes = (remaining.inSeconds / 60).ceil().clamp(1, 1 << 20);
    return 'Too many attempts, try again in $minutes min';
  }

  static bool isOffline(ApiFailure failure) =>
      failure.kind == ApiFailureKind.network || failure.kind == ApiFailureKind.timeout;

  /// The server's message is shown only for documented business answers, which are
  /// written to be safe; anything else gets a generic text, never internals.
  static String of(ApiFailure failure) => switch (failure.kind) {
    ApiFailureKind.network || ApiFailureKind.timeout => offline,
    ApiFailureKind.rateLimited => failure.retryAfter == null ? tooManyLater : tooManyIn(failure.retryAfter!),
    ApiFailureKind.notFound || ApiFailureKind.forbidden => notAvailable,
    ApiFailureKind.business || ApiFailureKind.conflict => failure.message ?? generic,
    // D-119: the SUPER_ADMIN's maintenance text.
    ApiFailureKind.maintenance => failure.message ?? maintenance,
    _ => generic,
  };
}
