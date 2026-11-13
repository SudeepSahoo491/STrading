/// Owned Things state (D-071 as amended by D-099).
///
/// The library comes from the server whenever it can be reached; each answer is kept as the
/// sealed offline record (titles and types only) and local copies the server no longer lists
/// as active are removed. When the server cannot be reached, the library shows that record:
/// the items already on this device open; nothing else can (a revocation made while the phone
/// is offline is only learned when it reconnects).
library;

import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../../core/media/protected_store.dart';
import '../../../core/network/api_failure.dart';
import '../../../core/providers.dart';
import '../../auth/application/session_controller.dart';
import '../data/owned_models.dart';
import '../data/owned_repository.dart';
import 'owned_delivery.dart';

final ownedRepositoryProvider = Provider<OwnedRepository>((ref) => OwnedRepository(ref.watch(apiClientProvider)));

final ownedDeliveryProvider = Provider<OwnedDelivery>(
  (ref) => OwnedDelivery(repository: ref.watch(ownedRepositoryProvider), store: ref.watch(protectedMediaStoreProvider)),
);

/// The account whose items may be shown: the confirmed session's, or the offline library's.
final ownedAccountProvider = Provider<String?>((ref) {
  final state = ref.watch(sessionControllerProvider);
  return switch (state) {
    SignedInSession(:final account) => account.publicId,
    OfflineLibrarySession(:final account) => account.publicId,
    _ => null,
  };
});

/// Where the library comes from: the confirmed session's account from the server, or the
/// offline library's account from the device record. The library is rebuilt when either part
/// changes, so returning online from the offline library loads the server's list.
typedef OwnedLibraryScope = ({String account, bool offline});

final ownedLibraryScopeProvider = Provider<OwnedLibraryScope?>((ref) {
  final state = ref.watch(sessionControllerProvider);
  return switch (state) {
    SignedInSession(:final account) => (account: account.publicId, offline: false),
    OfflineLibrarySession(:final account) => (account: account.publicId, offline: true),
    _ => null,
  };
});

enum LibrarySource { server, device }

class OwnedLibrary {
  const OwnedLibrary({required this.items, required this.onDevice, required this.source, this.policy});

  final List<OwnedItem> items;

  /// Licences with a complete, verified copy in the protected store.
  final Set<String> onDevice;
  final LibrarySource source;

  /// The server's viewer policy (null when shown from the device record).
  final ViewerPolicy? policy;

  bool isOnDevice(OwnedItem item) => onDevice.contains(item.licenceId);
}

class OwnedLibraryState {
  const OwnedLibraryState({this.library, this.failure, this.loading = true});

  final OwnedLibrary? library;
  final ApiFailure? failure;
  final bool loading;
}

class OwnedLibraryNotifier extends Notifier<OwnedLibraryState> {
  static const int maxPages = 10;
  int _generation = 0;

  ProtectedMediaStore get _store => ref.read(protectedMediaStoreProvider);

  @override
  OwnedLibraryState build() {
    final scope = ref.watch(ownedLibraryScopeProvider);
    _generation++;
    if (scope == null) return const OwnedLibraryState(loading: false);
    Future.microtask(refresh);
    return const OwnedLibraryState();
  }

  Future<void> refresh() async {
    final scope = ref.read(ownedLibraryScopeProvider);
    if (scope == null) return;
    final account = scope.account;
    final generation = ++_generation;
    final offlineMode = scope.offline;
    if (state.library == null) state = OwnedLibraryState(library: state.library);
    if (offlineMode) {
      await _fromDevice(account, generation, null);
      return;
    }
    try {
      final items = <OwnedItem>[];
      ViewerPolicy? policy;
      String? cursor;
      for (var page = 0; page < maxPages; page++) {
        final result = await ref.read(ownedRepositoryProvider).items(cursor);
        items.addAll(result.items);
        policy = result.meta?.policy;
        cursor = result.nextCursor;
        if (cursor == null) break;
      }
      final onDevice = await _reconcile(account, items, policy);
      if (!ref.mounted || generation != _generation) return;
      state = OwnedLibraryState(
        loading: false,
        library: OwnedLibrary(items: items, onDevice: onDevice, source: LibrarySource.server, policy: policy),
      );
    } on ApiFailure catch (failure) {
      if (!ref.mounted || generation != _generation) return;
      if (failure.kind == ApiFailureKind.network || failure.kind == ApiFailureKind.timeout) {
        await _fromDevice(account, generation, failure);
      } else {
        state = OwnedLibraryState(loading: false, library: state.library, failure: failure);
      }
    }
  }

  /// Keeps the sealed record, removes copies the server no longer lists as active, and
  /// returns the licences available on this device.
  Future<Set<String>> _reconcile(String account, List<OwnedItem> items, ViewerPolicy? policy) async {
    try {
      await _store.saveLibrary(account, encodeLibrary(items));
      final active = {for (final i in items.where((i) => i.active)) i.licenceId};
      final stored = await _store.available(account, [for (final i in items) i.licenceId]);
      for (final licence in stored.difference(active)) {
        await _store.delete(account, licence);
      }
      if (policy != null && !policy.offlineViewingAllowed) return const {};
      return stored.intersection(active);
    } on ProtectedStoreFailure {
      return const {};
    }
  }

  Future<void> _fromDevice(String account, int generation, ApiFailure? failure) async {
    List<OwnedItem> items = const [];
    Set<String> onDevice = const {};
    try {
      final json = await _store.loadLibrary(account);
      items = json == null ? const [] : decodeLibrary(json);
      onDevice = await _store.available(account, [for (final i in items) i.licenceId]);
    } on Object {
      items = const [];
    }
    if (!ref.mounted || generation != _generation) return;
    state = OwnedLibraryState(
      loading: false,
      failure: failure,
      library: OwnedLibrary(items: items, onDevice: onDevice, source: LibrarySource.device),
    );
  }

  /// After a delivery or a removal: re-read the device copies without a server call.
  Future<void> deviceChanged() async {
    final account = ref.read(ownedAccountProvider);
    final library = state.library;
    if (account == null || library == null) return;
    try {
      final onDevice = await _store.available(account, [for (final i in library.items) i.licenceId]);
      state = OwnedLibraryState(
        loading: false,
        library: OwnedLibrary(items: library.items, onDevice: onDevice, source: library.source, policy: library.policy),
      );
    } on ProtectedStoreFailure {
      // The next refresh shows the truth.
    }
  }
}

final ownedLibraryProvider = NotifierProvider<OwnedLibraryNotifier, OwnedLibraryState>(OwnedLibraryNotifier.new);
