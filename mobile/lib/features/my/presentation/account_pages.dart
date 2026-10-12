/// MY account pages (screen spec §8.11–§8.13): Security & sessions, Privacy, Account
/// settings, and the Terms and Privacy Policy entries.
///
/// * Sessions: `GET /v1/auth/sessions` shows platform, app version, created and last
///   seen, with "This device" on the current one; nothing else (no IP, token or device
///   ID) is in the contract. Another session is signed out with
///   `DELETE /v1/auth/sessions/{id}` after a confirmation; this device signs out through
///   the session manager (server revoke, then the device is always cleared), so there is
///   one sign-out path. An ended session (expired, revoked, replaced) is handled by the
///   API client and the session manager as everywhere else; the app never guesses why
///   it ended (Q-067).
/// * Account settings: the username (read only, D-043), the UID and `•••1234`. There is
///   no deletion row until that flow exists (Q-022), and no control that saves nothing.
/// * Terms and Privacy Policy: no endpoint serves the document text yet (D-1), so these
///   pages say so; they never show invented text or claim a version is current.
library;

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';
import 'package:material_symbols_icons/symbols.dart';

import '../../../app/routes.dart';
import '../../../core/format/display_format.dart';
import '../../../core/network/api_failure.dart';
import '../../../design/design.dart';
import '../../auth/application/session_controller.dart';
import '../../shared/account_scope.dart';
import '../../shared/loading.dart';
import '../../shared/record_list.dart';
import '../../shared/screen_parts.dart';
import '../application/my_providers.dart';
import '../data/my_models.dart';
import 'my_page.dart' show confirmLogOut;

class SessionsPage extends ConsumerStatefulWidget {
  const SessionsPage({super.key});

  @override
  ConsumerState<SessionsPage> createState() => _SessionsPageState();
}

class _SessionsPageState extends ConsumerState<SessionsPage> {
  String? _busy;
  String? _error;

  Future<void> _refresh() => ref.read(sessionsProvider.notifier).refresh();

  Future<void> _signOutOther(AccountSession session) async {
    final confirmed = await showStConfirmDialog(
      context,
      title: 'Sign out this session?',
      message: '${platformName(session.platform)} will need to sign in again.',
      confirmLabel: 'Sign out',
    );
    if (!confirmed || !mounted) return;
    setState(() {
      _busy = session.sessionId;
      _error = null;
    });
    try {
      await ref.read(myRepositoryProvider).revokeSession(session.sessionId);
      if (!mounted) return;
      setState(() => _busy = null);
      showStSnackbar(context, 'Session signed out');
    } on ApiFailure catch (failure) {
      if (!mounted) return;
      setState(() {
        _busy = null;
        // A session that is already gone answers 404: the list is simply re-read.
        _error = failure.kind == ApiFailureKind.notFound ? null : AccountText.of(failure);
      });
    }
    await _refresh();
  }

  Future<void> _signOutHere() async {
    final confirmed = await confirmLogOut(context);
    if (!confirmed || !mounted) return;
    setState(() => _busy = 'current');
    await ref.read(sessionControllerProvider.notifier).signOut();
  }

  @override
  Widget build(BuildContext context) {
    final colors = AppColors.of(context);
    final state = ref.watch(sessionsProvider);
    final sessions = state.value;
    final failure = state.failure;
    return RecordPage(
      title: 'Security & sessions',
      fallback: Routes.my,
      onRefresh: _refresh,
      children: [
        const NoteText('Devices signed in to your account. Signing in on another device ends the session here.'),
        const SizedBox(height: Space.s3),
        if (sessions == null)
          state.phase == LoadPhase.failed && failure != null
              ? failureState(failure, _refresh)
              : const DelayedSkeleton(child: SkeletonRows(count: 2))
        else ...[
          if (_error != null) ...[
            Semantics(
              container: true,
              liveRegion: true,
              child: Text(_error!, style: AppType.bodyS.copyWith(color: colors.errorText)),
            ),
            const SizedBox(height: Space.s2),
          ],
          StCard(
            padding: EdgeInsets.zero,
            child: Column(
              children: [
                for (var i = 0; i < sessions.length; i++) ...[
                  if (i > 0) const Divider(indent: Space.s4, endIndent: Space.s4),
                  SessionRow(
                    session: sessions[i],
                    busy: _busy == sessions[i].sessionId || (sessions[i].current && _busy == 'current'),
                    onSignOut: _busy != null
                        ? null
                        : sessions[i].current
                        ? _signOutHere
                        : () => _signOutOther(sessions[i]),
                  ),
                ],
              ],
            ),
          ),
        ],
      ],
    );
  }
}

/// "ANDROID" or "android" → "Android"; the server's platform word, capitalised for display only.
String platformName(String platform) =>
    platform.isEmpty ? 'Unknown device' : '${platform[0].toUpperCase()}${platform.substring(1).toLowerCase()}';

class SessionRow extends StatelessWidget {
  const SessionRow({required this.session, required this.busy, required this.onSignOut, super.key});

  final AccountSession session;
  final bool busy;
  final VoidCallback? onSignOut;

  @override
  Widget build(BuildContext context) {
    final colors = AppColors.of(context);
    final name = platformName(session.platform);
    final version = 'App ${session.appVersion}';
    final created = 'Signed in ${formatDateTime(session.createdAt)}';
    final seen = 'Last active ${formatDateTime(session.lastSeenAt)}';
    return Padding(
      padding: const EdgeInsets.symmetric(horizontal: Space.s4, vertical: Space.s3),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Semantics(
            container: true,
            label: '$name, $version, $created, $seen${session.current ? ', this device' : ''}',
            excludeSemantics: true,
            child: Row(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                StIconTile(icon: session.current ? Symbols.smartphone_rounded : Symbols.devices_other_rounded),
                const SizedBox(width: Space.s3),
                Expanded(
                  child: Column(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    children: [
                      Wrap(
                        spacing: Space.s2,
                        runSpacing: Space.s1,
                        crossAxisAlignment: WrapCrossAlignment.center,
                        children: [
                          Text(name, style: AppType.titleS.copyWith(color: colors.textPrimary)),
                          if (session.current)
                            const StStatusPill(
                              family: StatusFamily.verified,
                              label: 'This device',
                              icon: Symbols.check_circle_rounded,
                            ),
                        ],
                      ),
                      Text(version, style: AppType.bodyS.copyWith(color: colors.textSecondary)),
                      Text(created, style: AppType.caption.copyWith(color: colors.textTertiary)),
                      Text(seen, style: AppType.caption.copyWith(color: colors.textTertiary)),
                    ],
                  ),
                ),
              ],
            ),
          ),
          Padding(
            padding: const EdgeInsets.only(left: Sizes.iconTile),
            child: StButton.text(
              label: session.current ? 'Log out of this device' : 'Sign out',
              semanticLabel: session.current ? 'Log out of this device' : 'Sign out $name session',
              loading: busy,
              onPressed: onSignOut,
            ),
          ),
        ],
      ),
    );
  }
}

/// Privacy (screen spec §8.12): what the app does and does not ask for (§66), from the
/// app's own permissions, and the Privacy Policy entry.
class PrivacyPage extends StatelessWidget {
  const PrivacyPage({super.key});

  static const List<String> facts = [
    "STrading doesn't ask for access to your contacts, location, microphone, camera, SMS or call logs.",
    'Sign-in codes arrive by SMS without the app reading your messages.',
    'Files you upload are chosen with the system file picker; the app gets no access to your other files.',
    'Your phone number is shown only as its last four digits.',
  ];

  @override
  Widget build(BuildContext context) {
    final colors = AppColors.of(context);
    return RecordPage(
      title: 'Privacy',
      fallback: Routes.my,
      onRefresh: () async {},
      needsConnection: false,
      children: [
        StCard(
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              for (var i = 0; i < facts.length; i++) ...[
                if (i > 0) const SizedBox(height: Space.s3),
                NoteText(facts[i], style: AppType.bodyM.copyWith(color: colors.textPrimary)),
              ],
            ],
          ),
        ),
        const SizedBox(height: Space.s4),
        StCard(
          padding: EdgeInsets.zero,
          child: StListRow(
            leading: const StIconTile(icon: Symbols.policy_rounded),
            title: 'Privacy Policy',
            trailing: const Icon(Symbols.chevron_right_rounded),
            onTap: () => context.push(Routes.myPrivacyPolicy),
          ),
        ),
      ],
    );
  }
}

class AccountSettingsPage extends ConsumerWidget {
  const AccountSettingsPage({super.key});

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final colors = AppColors.of(context);
    final account = ref.watch(signedInAccountProvider);
    Widget item(String label, String value, {String? note, bool mono = false, String? spoken}) => Semantics(
      container: true,
      label: '$label, ${spoken ?? value}${note == null ? '' : '. $note'}',
      excludeSemantics: true,
      child: Padding(
        padding: const EdgeInsets.symmetric(horizontal: Space.s4, vertical: Space.s3),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Text(label, style: AppType.labelM.copyWith(color: colors.textSecondary)),
            Text(value, style: (mono ? AppType.monoId : AppType.bodyL).copyWith(color: colors.textPrimary)),
            if (note != null) Text(note, style: AppType.caption.copyWith(color: colors.textTertiary)),
          ],
        ),
      ),
    );
    return RecordPage(
      title: 'Account settings',
      fallback: Routes.my,
      onRefresh: () async {},
      needsConnection: false,
      children: [
        if (account != null)
          StCard(
            padding: EdgeInsets.zero,
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.stretch,
              children: [
                item('Username', account.username, note: "Your username can't be changed"),
                const Divider(indent: Space.s4, endIndent: Space.s4),
                item('UID', account.publicId, mono: true, spoken: spellOut(account.publicId)),
                const Divider(indent: Space.s4, endIndent: Space.s4),
                item('Phone', '•••${account.phoneLast4}', spoken: 'ending ${account.phoneLast4}'),
              ],
            ),
          ),
      ],
    );
  }
}

/// Terms or Privacy Policy (screen spec §8.13). The text needs D-1; until then the page
/// says it can't be opened here, and shows a version only when the server lists it as
/// waiting for acceptance.
class LegalDocumentPage extends ConsumerWidget {
  const LegalDocumentPage({required this.documentType, required this.title, super.key});

  /// `TERMS` or `PRIVACY` (the contract's document types).
  final String documentType;
  final String title;

  static const String unavailable = "This document can't be opened in the app yet.";

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final account = ref.watch(signedInAccountProvider);
    final pending = account?.termsRequired.where((d) => d.documentType == documentType).firstOrNull;
    return RecordPage(
      title: title,
      fallback: Routes.my,
      onRefresh: () async {},
      needsConnection: false,
      children: [
        const StBanner(family: StatusFamily.info, icon: Symbols.info_rounded, message: unavailable),
        if (pending != null) ...[
          const SizedBox(height: Space.s3),
          NoteText('Version ${pending.version} is waiting for your acceptance.'),
        ],
      ],
    );
  }
}
