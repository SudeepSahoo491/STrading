/// The Home Tutorial button's state for this account on this phone (owner decision D-155):
///
/// * **Unread** (red dot) while the server's tutorial `content_version` differs from the one
///   last opened or marked as read.
/// * **Hide for now**: gone until the app is opened again (kept in memory only).
/// * **Remove permanently**: gone until the Super Admin publishes something new; then it comes
///   back once, with the red dot (owner's choice). There is no other way to open the tutorial.
///
/// Only two version strings are kept, in the app's secure store, per account. Nothing about the
/// tutorial is ever sent back to the server.
library;

import 'dart:convert';

import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../../core/providers.dart';
import '../../shared/account_scope.dart';
import '../data/support_models.dart';
import 'support_providers.dart';

class TutorialPrefs {
  const TutorialPrefs({this.readVersion, this.removedVersion});

  final String? readVersion;
  final String? removedVersion;

  TutorialPrefs copyWith({String? readVersion, String? removedVersion}) => TutorialPrefs(
    readVersion: readVersion ?? this.readVersion,
    removedVersion: removedVersion ?? this.removedVersion,
  );
}

/// What the Home button shows.
class TutorialButton {
  const TutorialButton({required this.visible, required this.unread, this.resources});

  static const TutorialButton hidden = TutorialButton(visible: false, unread: false);

  final bool visible;
  final bool unread;
  final HelpResources? resources;
}

class TutorialPrefsNotifier extends AsyncNotifier<TutorialPrefs> {
  String? _account;

  String get _key => 'tutorial.button.$_account';

  @override
  Future<TutorialPrefs> build() async {
    _account = ref.watch(accountScopeProvider);
    if (_account == null) return const TutorialPrefs();
    try {
      final raw = await ref.read(secureStoreProvider).read(_key);
      if (raw == null) return const TutorialPrefs();
      final json = jsonDecode(raw);
      if (json is! Map<String, dynamic>) return const TutorialPrefs();
      return TutorialPrefs(
        readVersion: json['read'] is String ? json['read'] as String : null,
        removedVersion: json['removed'] is String ? json['removed'] as String : null,
      );
    } on Object {
      return const TutorialPrefs();
    }
  }

  Future<void> _save(TutorialPrefs prefs) async {
    state = AsyncData(prefs);
    if (_account == null) return;
    try {
      await ref
          .read(secureStoreProvider)
          .write(_key, jsonEncode({'read': prefs.readVersion, 'removed': prefs.removedVersion}));
    } on Object {
      // Kept in memory for this run; the worst case is the dot showing again next time.
    }
  }

  TutorialPrefs get _current => state.value ?? const TutorialPrefs();

  Future<void> markRead(String version) => _save(_current.copyWith(readVersion: version));

  Future<void> removePermanently(String version) =>
      _save(_current.copyWith(readVersion: version, removedVersion: version));
}

final tutorialPrefsProvider = AsyncNotifierProvider<TutorialPrefsNotifier, TutorialPrefs>(TutorialPrefsNotifier.new);

/// "Hide for now": true until the app process starts again.
class TutorialHiddenNotifier extends Notifier<bool> {
  @override
  bool build() => false;

  void hide() => state = true;
}

final tutorialHiddenForNowProvider = NotifierProvider<TutorialHiddenNotifier, bool>(TutorialHiddenNotifier.new);

final tutorialButtonProvider = Provider.autoDispose<TutorialButton>((ref) {
  final resources = ref.watch(helpResourcesProvider).value;
  final prefs = ref.watch(tutorialPrefsProvider).value;
  final version = resources?.contentVersion;
  if (resources == null || prefs == null || version == null || resources.tutorials.isEmpty) {
    return TutorialButton.hidden;
  }
  if (ref.watch(tutorialHiddenForNowProvider)) return TutorialButton.hidden;
  if (prefs.removedVersion == version) return TutorialButton.hidden;
  return TutorialButton(visible: true, unread: prefs.readVersion != version, resources: resources);
});
