/// Owned Things (screen spec §8.4, §8.5, §8.7; UI_SPEC §9; D-071 as amended by D-099).
///
/// * Library: the server's owned items (title, type, licence status) and whether each is on
///   this device. Offline it shows the sealed record of the last list: items on this device
///   open, others say they need the internet first.
/// * Item: licence ID, acquired date, licence status, the licence's resale permission as the
///   server states it (no "Sell this item" until the server reports eligibility, D-4),
///   "Get it on this device" (the one-time delivery, verified and encrypted), "Open" from the
///   device, and "View certificate" (online only, never stored).
/// * Owning is the server's word: a file on the device opens only for an item the server
///   listed for this account, and only while its record says it is active.
library;

import 'dart:async';
import 'dart:typed_data';

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';
import 'package:material_symbols_icons/symbols.dart';

import '../../../app/routes.dart';
import '../../../core/format/display_format.dart';
import '../../../core/media/protected_store.dart';
import '../../../core/network/api_failure.dart';
import '../../../core/network/connectivity.dart';
import '../../../core/providers.dart';
import '../../../design/design.dart';
import '../../auth/application/session_controller.dart';
import '../../buy/domain/product_type.dart';
import '../../shared/record_list.dart';
import '../../shared/screen_parts.dart';
import '../../shared/status_display.dart';
import '../application/owned_auto_delivery.dart';
import '../application/owned_delivery.dart';
import '../application/owned_providers.dart';
import '../data/owned_models.dart';
import 'viewers.dart';

abstract final class OwnedText {
  static const String title = 'Owned Things';
  static const String onDevice = 'In your phone';
  static const String notOnDevice = 'Not in your phone';
  static const String needsInternet = 'Connect to the internet to get this item on this device';
  static const String deliveredElsewhere =
      "This item was already delivered to STrading and isn't on this device. Contact Customer Care.";
  static const String inactive = 'Licence no longer active';
  static const String suspended = 'Access suspended — contact support';
  static const String getOnDevice = 'Get on your phone';
  static const String open = 'Open';
  static const String certificate = 'View certificate';
  static const String certificateOffline = 'Connect to the internet to view the certificate';
  static const String empty = 'No purchases yet';
  static const String emptyLine = 'Products you buy appear here once your purchase is complete.';
  static const String offlineBanner = "You're offline. Items on this device still open.";
  static const String resaleAllowed = 'Your licence permits resale';
  static const String resaleNotAllowed = "Your licence doesn't permit resale";
  static const String resaleNotNow = "This item can't be resold right now";
  static const String resaleListed = 'Listed for sale';
  static const String sellThisItem = 'Sell this item';
  static const String viewListing = 'View listing';
  static const String deliveryNote =
      'The file is checked against the purchased product and kept encrypted in STrading only. '
      'It opens here, also offline. It is not saved to your phone\'s files and cannot be shared.';
  static const String revocationNote = 'Changes to your licence made while you are offline apply when you reconnect.';
  static const String noSpace = 'Not enough free storage on this phone. Free some space and try again.';
  static const String mismatch = "The file didn't arrive complete. Try again.";
  static const String network = "You're offline. Try again when you're connected.";
  static const String failed = "This couldn't be completed. Try again.";
  // D-156: automatic download and deleting the phone copy.
  static const String downloading = 'Getting it on your phone…';
  static const String removedFromPhone = 'Deleted from your phone';
  static const String removedNote =
      "You deleted this item from your phone. It can't be downloaded again. Your licence, "
      'certificate and purchase history stay.';
  static const String deleteFromPhone = 'Delete from this phone';
  static const String deleteQuestion = 'Delete from this phone?';
  static const String deleteMessage = "You can't get it back. Your licence, certificate and purchase history stay.";
  static const String deleted = 'Deleted from this phone';

  static String delivery(DeliveryFailureKind kind) => switch (kind) {
    DeliveryFailureKind.noSpace => noSpace,
    DeliveryFailureKind.mismatch => mismatch,
    DeliveryFailureKind.network => network,
    DeliveryFailureKind.alreadyDelivered => deliveredElsewhere,
    DeliveryFailureKind.notAvailable => inactive,
    DeliveryFailureKind.server => failed,
  };
}

PillSpec licencePill(OwnedItem item) {
  if (item.accessStatus == AccessStatus.suspended || item.licenceStatus == LicenceStatus.suspended) {
    return const PillSpec('Suspended', StatusFamily.frozen, Symbols.ac_unit_rounded);
  }
  return switch (item.licenceStatus) {
    LicenceStatus.active when item.accessStatus == AccessStatus.active => const PillSpec(
      'Active',
      StatusFamily.verified,
      Symbols.verified_rounded,
    ),
    LicenceStatus.transferred => const PillSpec('Transferred', StatusFamily.neutral, Symbols.swap_horiz_rounded),
    LicenceStatus.expired => const PillSpec('Expired', StatusFamily.neutral, Symbols.hourglass_disabled_rounded),
    _ => const PillSpec('Revoked', StatusFamily.error, Symbols.block_rounded),
  };
}

/// Opens a stored item in its viewer (works offline).
Future<void> openFromDevice(BuildContext context, WidgetRef ref, String account, OwnedItem item) async {
  final store = ref.read(protectedMediaStoreProvider);
  final navigator = Navigator.of(context, rootNavigator: true);
  StoredItem? stored;
  try {
    stored = await store.info(account, item.licenceId);
  } on ProtectedStoreFailure {
    stored = null;
  }
  if (stored == null || stored.files.isEmpty) {
    if (context.mounted) showStSnackbar(context, ViewerText.unreadable);
    unawaited(ref.read(ownedLibraryProvider.notifier).deviceChanged());
    return;
  }
  final files = [...stored.files]..sort((a, b) => a.index.compareTo(b.index));
  final kind = viewerKindOf(files.first.mimeType);
  Future<Uint8List> read(int index) => store.readAll(account, item.licenceId, index);
  final Widget page;
  switch (kind) {
    case ViewerKind.photo:
      final photos = files.where((f) => viewerKindOf(f.mimeType) == ViewerKind.photo).toList();
      page = PhotoViewerPage(title: item.title, count: photos.length, load: (i) => read(photos[i].index));
    case ViewerKind.svg:
      final Uint8List bytes;
      try {
        bytes = await read(files.first.index);
      } on ProtectedStoreFailure {
        if (context.mounted) showStSnackbar(context, ViewerText.unreadable);
        return;
      }
      page = SvgViewerPage(title: item.title, bytes: bytes);
    case ViewerKind.pdf:
      final Uint8List bytes;
      try {
        bytes = await read(files.first.index);
      } on ProtectedStoreFailure {
        if (context.mounted) showStSnackbar(context, ViewerText.unreadable);
        return;
      }
      page = PdfViewerPage(title: item.title, bytes: bytes);
    case ViewerKind.video || ViewerKind.audio:
      page = MediaPlayerPage(
        title: item.title,
        account: account,
        licence: item.licenceId,
        index: files.first.index,
        video: kind == ViewerKind.video,
      );
    case ViewerKind.unsupported:
      if (context.mounted) showStSnackbar(context, ViewerText.unreadable);
      return;
  }
  await navigator.push(MaterialPageRoute<void>(builder: (_) => page, fullscreenDialog: true));
}

/// One library row: type tile, title, licence pill and the device state.
class OwnedRow extends StatelessWidget {
  const OwnedRow({
    required this.item,
    required this.onDevice,
    required this.onTap,
    this.downloading = false,
    this.removed = false,
    super.key,
  });

  final OwnedItem item;
  final bool onDevice;
  final VoidCallback? onTap;

  /// D-156: being fetched right now, or deleted from this phone by the buyer.
  final bool downloading;
  final bool removed;

  @override
  Widget build(BuildContext context) {
    final pill = licencePill(item);
    final device = onDevice
        ? OwnedText.onDevice
        : downloading
        ? OwnedText.downloading
        : removed
        ? OwnedText.removedFromPhone
        : OwnedText.notOnDevice;
    final type = productTypeDisplay(item.productType).label;
    return StListRow(
      leading: StIconTile(icon: productTypeDisplay(item.productType).icon),
      title: item.title,
      subtitle: '$type · ${formatDate(item.acquiredAt)}',
      detail: Padding(
        padding: const EdgeInsets.only(top: Space.s1),
        child: Wrap(
          spacing: Space.s2,
          runSpacing: Space.s1,
          crossAxisAlignment: WrapCrossAlignment.center,
          children: [
            pill.pill(),
            StStatusPill(
              family: onDevice ? StatusFamily.info : StatusFamily.neutral,
              label: device,
              icon: onDevice ? Symbols.offline_pin_rounded : Symbols.cloud_download_rounded,
            ),
          ],
        ),
      ),
      trailing: onTap == null ? null : const Icon(Symbols.chevron_right_rounded),
      semanticLabel: '${item.title}, $type, ${pill.label}, $device',
      onTap: onTap,
    );
  }
}

/// The library list (online route `/my/owned`, and the body of the offline library).
class OwnedLibraryList extends ConsumerWidget {
  const OwnedLibraryList({required this.offlineMode, super.key});

  /// The restricted offline library at start: rows open from the device directly.
  final bool offlineMode;

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final state = ref.watch(ownedLibraryProvider);
    final library = state.library;
    final account = ref.watch(ownedAccountProvider);
    final delivering = ref.watch(autoDeliveryProvider);
    final removed = ref.watch(removedFromPhoneProvider).value ?? const <String>{};
    final failure = state.failure;
    if (library == null) {
      if (!state.loading && failure != null) {
        return failureState(failure, ref.read(ownedLibraryProvider.notifier).refresh);
      }
      return const DelayedSkeleton(child: SkeletonRows());
    }
    final colors = AppColors.of(context);
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        if (library.source == LibrarySource.device) ...[
          const StBanner(family: StatusFamily.info, icon: Symbols.cloud_off_rounded, message: OwnedText.offlineBanner),
          const SizedBox(height: Space.s3),
        ],
        if (library.items.isEmpty)
          const StStateBlock(motif: SpotMotif.seal, title: OwnedText.empty, message: OwnedText.emptyLine)
        else
          StCard(
            padding: EdgeInsets.zero,
            child: Column(
              children: [
                for (var i = 0; i < library.items.length; i++) ...[
                  if (i > 0) const Divider(indent: Space.s4, endIndent: Space.s4),
                  OwnedRow(
                    item: library.items[i],
                    onDevice: library.isOnDevice(library.items[i]),
                    downloading: delivering.isDelivering(library.items[i].licenceId),
                    removed: removed.contains(library.items[i].licenceId),
                    onTap: () {
                      final item = library.items[i];
                      if (library.source == LibrarySource.device || offlineMode) {
                        if (library.isOnDevice(item) && account != null) {
                          unawaited(openFromDevice(context, ref, account, item));
                        } else {
                          showStSnackbar(context, OwnedText.needsInternet);
                        }
                      } else {
                        context.push(Routes.myOwnedItem(item.licenceId));
                      }
                    },
                  ),
                ],
              ],
            ),
          ),
        const SizedBox(height: Space.s3),
        NoteText(OwnedText.revocationNote, style: AppType.caption.copyWith(color: colors.textTertiary)),
      ],
    );
  }
}

class OwnedThingsPage extends ConsumerWidget {
  const OwnedThingsPage({super.key});

  @override
  Widget build(BuildContext context, WidgetRef ref) => RecordPage(
    title: OwnedText.title,
    fallback: Routes.my,
    onRefresh: ref.read(ownedLibraryProvider.notifier).refresh,
    // Owned Things stays visible offline (D-071, D-099): the device record is shown instead.
    needsConnection: false,
    children: const [OwnedLibraryList(offlineMode: false)],
  );
}

/// The restricted offline library at start (D-099): only the last confirmed account's items on
/// this device; everything else waits for the server.
class OfflineLibraryPage extends ConsumerWidget {
  const OfflineLibraryPage({super.key});

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final state = ref.watch(sessionControllerProvider);
    final colors = AppColors.of(context);
    final username = state is OfflineLibrarySession ? state.account.username : '';
    final side = recordSideMargin(context);
    final controller = ref.read(sessionControllerProvider.notifier);
    return ReconnectRefresher(
      onReconnect: () => unawaited(controller.restore()),
      child: ClayScope(
        child: Scaffold(
          appBar: const StTabTopBar(title: OwnedText.title, messageBox: SizedBox.shrink()),
          body: ListView(
            padding: EdgeInsets.fromLTRB(side, Space.s2, side, Space.s8),
            children: [
              NoteText(
                "Signed in as $username. STrading can't reach the server, so only items on this device are available.",
                style: AppType.bodyM.copyWith(color: colors.textSecondary),
              ),
              const SizedBox(height: Space.s3),
              StButton.secondary(
                label: 'Try again',
                icon: Symbols.refresh_rounded,
                expand: true,
                onPressed: () => unawaited(controller.restore()),
              ),
              const SizedBox(height: Space.s4),
              const OwnedLibraryList(offlineMode: true),
            ],
          ),
        ),
      ),
    );
  }
}

class OwnedItemPage extends ConsumerStatefulWidget {
  const OwnedItemPage({required this.licenceId, super.key});

  final String licenceId;

  @override
  ConsumerState<OwnedItemPage> createState() => _OwnedItemPageState();
}

class _OwnedItemPageState extends ConsumerState<OwnedItemPage> {
  LicenceDetail? _licence;
  bool _licenceFailed = false;
  bool _delivering = false;
  double? _progress;
  String? _error;
  bool _openingCertificate = false;

  @override
  void initState() {
    super.initState();
    unawaited(_sync());
  }

  OwnedItem? get _item {
    final items = ref.read(ownedLibraryProvider).library?.items ?? const [];
    for (final item in items) {
      if (item.licenceId == widget.licenceId) return item;
    }
    return null;
  }

  /// Online: the licence record, and the server's access state for the local copy.
  Future<void> _sync() async {
    final repo = ref.read(ownedRepositoryProvider);
    final account = ref.read(ownedAccountProvider);
    try {
      final licence = await repo.licence(widget.licenceId);
      if (mounted) setState(() => _licence = licence);
      final access = await repo.sync(widget.licenceId);
      if (access.purgeRequired && account != null) {
        await ref.read(protectedMediaStoreProvider).delete(account, widget.licenceId);
        await ref.read(ownedLibraryProvider.notifier).refresh();
      }
      // A copy that is stored but whose delivery the server did not record (lost answer).
      final item = _item;
      final library = ref.read(ownedLibraryProvider).library;
      if (item != null &&
          account != null &&
          library != null &&
          library.isOnDevice(item) &&
          item.deliveryStatus == DeliveryStatus.pending) {
        await ref.read(ownedDeliveryProvider).confirmStored(account, item);
        await ref.read(ownedLibraryProvider.notifier).refresh();
      }
    } on ApiFailure {
      if (mounted) setState(() => _licenceFailed = true);
    } on DeliveryFailure {
      // Sent again on the next visit.
    } on ProtectedStoreFailure {
      // The library refresh shows the truth.
    }
  }

  Future<void> _deliver(String account, OwnedItem item) async {
    setState(() {
      _delivering = true;
      _progress = 0;
      _error = null;
    });
    try {
      await ref
          .read(ownedDeliveryProvider)
          .deliver(
            account,
            item,
            onProgress: (received, total) {
              if (mounted && total > 0) setState(() => _progress = received / total);
            },
          );
      await ref.read(ownedLibraryProvider.notifier).refresh();
      if (mounted) showStSnackbar(context, 'Ready on this device');
    } on DeliveryFailure catch (failure) {
      if (mounted) setState(() => _error = OwnedText.delivery(failure.kind));
      await ref.read(ownedLibraryProvider.notifier).refresh();
    } finally {
      if (mounted) {
        setState(() {
          _delivering = false;
          _progress = null;
        });
      }
    }
  }

  /// D-156: removes this phone's copy only, after the buyer confirms.
  Future<void> _deleteFromPhone(OwnedItem item) async {
    final confirmed = await showStConfirmDialog(
      context,
      title: OwnedText.deleteQuestion,
      message: OwnedText.deleteMessage,
      confirmLabel: 'Delete',
    );
    if (!confirmed || !mounted) return;
    try {
      await ref.read(removedFromPhoneProvider.notifier).deleteFromPhone(item);
      if (mounted) showStSnackbar(context, OwnedText.deleted);
    } on ProtectedStoreFailure {
      if (mounted) showStSnackbar(context, OwnedText.failed);
    }
  }

  Future<void> _certificate(OwnedItem item) async {
    setState(() => _openingCertificate = true);
    final navigator = Navigator.of(context, rootNavigator: true);
    try {
      final bytes = await ref.read(ownedRepositoryProvider).certificate(item.licenceId);
      if (!mounted) return;
      await navigator.push(
        MaterialPageRoute<void>(
          builder: (_) => PdfViewerPage(title: 'Licence certificate', bytes: bytes),
          fullscreenDialog: true,
        ),
      );
    } on ApiFailure catch (failure) {
      if (mounted) {
        showStSnackbar(
          context,
          FailureText.isOffline(failure) ? OwnedText.certificateOffline : FailureText.of(failure),
        );
      }
    } finally {
      if (mounted) setState(() => _openingCertificate = false);
    }
  }

  @override
  Widget build(BuildContext context) {
    final colors = AppColors.of(context);
    final state = ref.watch(ownedLibraryProvider);
    final library = state.library;
    final item = _item;
    final account = ref.watch(ownedAccountProvider);
    final offline = ref.watch(connectivityProvider) == ConnectivityStatus.offline;
    final auto = ref.watch(autoDeliveryProvider);
    final removed = ref.watch(removedFromPhoneProvider).value ?? const <String>{};
    final autoProgress = auto.isDelivering(widget.licenceId) ? (auto.progress ?? 0) : null;
    final delivering = _delivering || autoProgress != null;
    final progress = _progress ?? autoProgress;
    return RecordPage(
      title: item?.title ?? OwnedText.title,
      fallback: Routes.myOwned,
      onRefresh: () async {
        await ref.read(ownedLibraryProvider.notifier).refresh();
        await _sync();
      },
      needsConnection: false,
      children: [
        if (item == null || library == null)
          state.loading
              ? const DelayedSkeleton(child: SkeletonRows(count: 2))
              : const StStateBlock(motif: SpotMotif.error, title: FailureText.notAvailable, message: OwnedText.inactive)
        else ...[
          _Details(item: item, licence: _licence, licenceFailed: _licenceFailed),
          if (_licence case final licence? when licence.activeListingId != null) ...[
            const SizedBox(height: Space.s3),
            StButton(
              label: OwnedText.viewListing,
              variant: StButtonVariant.secondary,
              expand: true,
              onPressed: () => unawaited(context.push(Routes.sellListing(licence.activeListingId!))),
            ),
          ] else if (_licence?.resaleEligible ?? false) ...[
            const SizedBox(height: Space.s3),
            StButton(
              label: OwnedText.sellThisItem,
              expand: true,
              onPressed: () async {
                await context.push<void>(Routes.sellResale(widget.licenceId));
                if (mounted) await _sync();
              },
            ),
          ],
          const SizedBox(height: Space.s4),
          if (library.isOnDevice(item)) ...[
            StButton(
              label: OwnedText.open,
              icon: Symbols.open_in_full_rounded,
              expand: true,
              onPressed: account == null ? null : () => unawaited(openFromDevice(context, ref, account, item)),
            ),
            const SizedBox(height: Space.s2),
            StButton.text(label: OwnedText.deleteFromPhone, onPressed: () => unawaited(_deleteFromPhone(item))),
          ] else if (!item.active)
            StBanner(
              family: StatusFamily.restricted,
              icon: Symbols.lock_rounded,
              message: item.accessStatus == AccessStatus.suspended ? OwnedText.suspended : OwnedText.inactive,
            )
          else if (removed.contains(item.licenceId))
            const StBanner(family: StatusFamily.info, icon: Symbols.info_rounded, message: OwnedText.removedNote)
          else if (item.deliveryStatus == DeliveryStatus.delivered)
            const StBanner(family: StatusFamily.info, icon: Symbols.info_rounded, message: OwnedText.deliveredElsewhere)
          else ...[
            StButton(
              label: autoProgress != null ? OwnedText.downloading : OwnedText.getOnDevice,
              icon: Symbols.download_for_offline_rounded,
              expand: true,
              loading: delivering,
              onPressed: offline || !item.canOpen || account == null || delivering
                  ? null
                  : () => unawaited(_deliver(account, item)),
            ),
            if (progress != null) ...[
              const SizedBox(height: Space.s2),
              StLinearProgress(value: progress, semanticLabel: 'Receiving the file'),
            ],
            if (offline) ...[const SizedBox(height: Space.s2), const NoteText(OwnedText.needsInternet)],
          ],
          if (_error != null) ...[
            const SizedBox(height: Space.s2),
            Semantics(
              container: true,
              liveRegion: true,
              child: Text(_error!, style: AppType.bodyS.copyWith(color: colors.errorText)),
            ),
          ],
          const SizedBox(height: Space.s3),
          StButton.secondary(
            label: OwnedText.certificate,
            icon: Symbols.workspace_premium_rounded,
            expand: true,
            loading: _openingCertificate,
            onPressed: offline || _openingCertificate ? null : () => unawaited(_certificate(item)),
          ),
          if (offline) ...[const SizedBox(height: Space.s1), const NoteText(OwnedText.certificateOffline)],
          const SizedBox(height: Space.s4),
          NoteText(OwnedText.deliveryNote, style: AppType.caption.copyWith(color: colors.textTertiary)),
        ],
      ],
    );
  }
}

class _Details extends StatelessWidget {
  const _Details({required this.item, required this.licence, required this.licenceFailed});

  final OwnedItem item;
  final LicenceDetail? licence;
  final bool licenceFailed;

  @override
  Widget build(BuildContext context) {
    final colors = AppColors.of(context);
    final pill = licencePill(item);
    final resale = licence == null
        ? null
        : switch (licence!) {
            LicenceDetail(activeListingId: != null) => OwnedText.resaleListed,
            LicenceDetail(resaleEligible: true) => OwnedText.resaleAllowed,
            LicenceDetail(resaleAllowed: true, status: LicenceStatus.active) => OwnedText.resaleNotNow,
            _ => OwnedText.resaleNotAllowed,
          };
    Widget row(String label, String value, {bool mono = false, String? spoken}) => Semantics(
      container: true,
      label: '$label, ${spoken ?? value}',
      excludeSemantics: true,
      child: Padding(
        padding: const EdgeInsets.symmetric(horizontal: Space.s4, vertical: Space.s3),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Text(label, style: AppType.labelM.copyWith(color: colors.textSecondary)),
            Text(value, style: (mono ? AppType.monoId : AppType.bodyL).copyWith(color: colors.textPrimary)),
          ],
        ),
      ),
    );
    return StCard(
      padding: EdgeInsets.zero,
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          Padding(
            padding: const EdgeInsets.fromLTRB(Space.s4, Space.s4, Space.s4, 0),
            child: Row(
              children: [
                StIconTile(icon: productTypeDisplay(item.productType).icon),
                const SizedBox(width: Space.s3),
                Expanded(
                  child: Text(
                    productTypeDisplay(item.productType).label,
                    style: AppType.titleS.copyWith(color: colors.textPrimary),
                  ),
                ),
                pill.pill(),
              ],
            ),
          ),
          row('Licence ID', item.licenceId, mono: true, spoken: spellOut(item.licenceId)),
          const Divider(indent: Space.s4, endIndent: Space.s4),
          row('Acquired', formatDate(item.acquiredAt)),
          if (resale != null) ...[
            const Divider(indent: Space.s4, endIndent: Space.s4),
            row('Resale', resale),
          ] else if (licenceFailed) ...[
            const Divider(indent: Space.s4, endIndent: Space.s4),
            row('Resale', 'Connect to the internet to see your licence terms'),
          ],
        ],
      ),
    );
  }
}
