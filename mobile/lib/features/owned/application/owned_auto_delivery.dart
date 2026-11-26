/// Owned Things on the phone by themselves (owner decision D-156, change request #29).
///
/// * **Auto-download:** while the app is open and online, every purchased item the server says
///   is owed to this phone (active, may be opened, not yet delivered) is fetched one after the
///   other through the same verified, encrypted delivery as "Get on your phone" (D-099). The
///   server can then let go of its copy sooner. It runs when the library loads: at start, on
///   return to the app, after a purchase completes, and on every refresh.
/// * **Delete from this phone:** the buyer may remove an item's copy. The purchase, licence,
///   certificate and any resale right stay on the server; the copy cannot be fetched again
///   (Q-068), so the app remembers, per account, which items the buyer deleted and never
///   fetches them again by itself.
library;

import 'dart:async';
import 'dart:convert';

import 'package:flutter/widgets.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../../core/media/protected_store.dart';
import '../../../core/providers.dart';
import '../data/owned_models.dart';
import 'owned_delivery.dart';
import 'owned_providers.dart';

/// Tests of the manual "Get on your phone" flow switch the automatic one off.
final ownedAutoDeliveryEnabledProvider = Provider<bool>((ref) => true);

/// The licences whose copy the buyer deleted from this phone (per account, secure store).
class RemovedFromPhoneNotifier extends AsyncNotifier<Set<String>> {
  String? _account;

  String get _key => 'owned.removed.$_account';

  @override
  Future<Set<String>> build() async {
    _account = ref.watch(ownedAccountProvider);
    if (_account == null) return const {};
    try {
      final raw = await ref.read(secureStoreProvider).read(_key);
      final json = raw == null ? null : jsonDecode(raw);
      return json is List
          ? {
              for (final id in json)
                if (id is String) id,
            }
          : const {};
    } on Object {
      return const {};
    }
  }

  /// Deletes the item's copy from this phone and remembers it.
  Future<void> deleteFromPhone(OwnedItem item) async {
    final account = _account;
    if (account == null) return;
    await ref.read(protectedMediaStoreProvider).delete(account, item.licenceId);
    final removed = {...(state.value ?? const <String>{}), item.licenceId};
    state = AsyncData(removed);
    try {
      await ref.read(secureStoreProvider).write(_key, jsonEncode(removed.toList()));
    } on Object {
      // Kept in memory for this run; the server still records the item as delivered.
    }
    await ref.read(ownedLibraryProvider.notifier).deviceChanged();
  }
}

final removedFromPhoneProvider = AsyncNotifierProvider<RemovedFromPhoneNotifier, Set<String>>(
  RemovedFromPhoneNotifier.new,
);

/// The item being fetched right now, with its progress (0–1, null before the size is known).
class AutoDeliveryState {
  const AutoDeliveryState({this.licenceId, this.progress});

  static const AutoDeliveryState idle = AutoDeliveryState();

  final String? licenceId;
  final double? progress;

  bool isDelivering(String licence) => licenceId == licence;
}

class AutoDeliveryNotifier extends Notifier<AutoDeliveryState> {
  bool _running = false;

  /// Items a failed attempt skips until the next start (no retry loop).
  final Set<String> _failed = {};

  @override
  AutoDeliveryState build() {
    ref.listen(ownedLibraryProvider, (_, next) {
      if (next.library?.source == LibrarySource.server) unawaited(run());
    });
    ref.listen(ownedAccountProvider, (previous, next) {
      if (previous != next) _failed.clear();
    });
    Future.microtask(run);
    return AutoDeliveryState.idle;
  }

  /// Fetches every owed item that is not on this phone yet, one after the other.
  Future<void> run() async {
    if (_running || !ref.read(ownedAutoDeliveryEnabledProvider)) return;
    _running = true;
    try {
      while (ref.mounted) {
        final account = ref.read(ownedAccountProvider);
        final library = ref.read(ownedLibraryProvider).library;
        if (account == null || library == null || library.source != LibrarySource.server) return;
        final removed = await ref.read(removedFromPhoneProvider.future);
        final next = library.items.where(
          (item) =>
              item.active &&
              item.canOpen &&
              item.deliveryStatus == DeliveryStatus.pending &&
              !library.isOnDevice(item) &&
              !removed.contains(item.licenceId) &&
              !_failed.contains(item.licenceId),
        );
        if (next.isEmpty) return;
        final item = next.first;
        state = AutoDeliveryState(licenceId: item.licenceId);
        try {
          await ref
              .read(ownedDeliveryProvider)
              .deliver(
                account,
                item,
                onProgress: (received, total) {
                  if (ref.mounted && total > 0) {
                    state = AutoDeliveryState(licenceId: item.licenceId, progress: received / total);
                  }
                },
              );
        } on DeliveryFailure catch (failure) {
          _failed.add(item.licenceId);
          if (failure.kind == DeliveryFailureKind.network) return;
        } on ProtectedStoreFailure {
          _failed.add(item.licenceId);
        }
        if (!ref.mounted) return;
        state = AutoDeliveryState.idle;
        // The server's answer now records the delivery (or the failure); read it again.
        await ref.read(ownedLibraryProvider.notifier).refresh();
      }
    } finally {
      _running = false;
      if (ref.mounted) state = AutoDeliveryState.idle;
    }
  }
}

final autoDeliveryProvider = NotifierProvider<AutoDeliveryNotifier, AutoDeliveryState>(AutoDeliveryNotifier.new);

/// Keeps the automatic delivery alive under the signed-in shell, and reloads the library when
/// the app comes back to the foreground (a purchase may have completed meanwhile).
class OwnedAutoDelivery extends ConsumerStatefulWidget {
  const OwnedAutoDelivery({required this.child, super.key});

  final Widget child;

  @override
  ConsumerState<OwnedAutoDelivery> createState() => _OwnedAutoDeliveryState();
}

class _OwnedAutoDeliveryState extends ConsumerState<OwnedAutoDelivery> with WidgetsBindingObserver {
  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addObserver(this);
  }

  @override
  void didChangeAppLifecycleState(AppLifecycleState state) {
    if (state == AppLifecycleState.resumed && ref.read(ownedAutoDeliveryEnabledProvider)) {
      unawaited(ref.read(ownedLibraryProvider.notifier).refresh());
    }
  }

  @override
  void dispose() {
    WidgetsBinding.instance.removeObserver(this);
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    if (ref.watch(ownedAutoDeliveryEnabledProvider)) {
      ref.listen(autoDeliveryProvider, (_, _) {});
      ref.listen(ownedLibraryProvider, (_, _) {});
    }
    return widget.child;
  }
}
