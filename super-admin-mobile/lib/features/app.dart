/// The app gate: a safe configuration, a phone with a screen lock, the local app lock, then the
/// server session. The lock only protects this screen; unlocking never reaches the server, so an
/// ended session still needs a full sign-in (owner D-105 item 9).
library;

import 'dart:async';

import 'package:flutter/material.dart';

import '../core/api_client.dart';
import '../core/identity.dart';
import '../core/platform_security.dart';
import '../core/session.dart';
import '../design/theme.dart';
import 'generic_pages.dart';
import 'shell.dart';
import 'sign_in_page.dart';

enum GateState { checking, noScreenLock, locked, unreachable, signedOut, signedIn }

class SuperAdminApp extends StatefulWidget {
  const SuperAdminApp({
    required this.transport,
    required this.security,
    required this.identity,
    required this.session,
    this.lockAfter = const Duration(minutes: 1),
    super.key,
  });

  final ApiTransport transport;
  final PlatformSecurity security;
  final IdentityProviders identity;
  final SessionManager session;
  final Duration lockAfter;

  @override
  State<SuperAdminApp> createState() => _SuperAdminAppState();
}

class _SuperAdminAppState extends State<SuperAdminApp> with WidgetsBindingObserver {
  final _navigator = GlobalKey<NavigatorState>();
  GateState _state = GateState.checking;
  DateTime? _leftAt;
  bool _unlocking = false;

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addObserver(this);
    widget.session
      ..onEnded = _sessionEnded
      ..onStepUp = _stepUp;
    unawaited(_gate());
  }

  @override
  void dispose() {
    WidgetsBinding.instance.removeObserver(this);
    super.dispose();
  }

  @override
  void didChangeAppLifecycleState(AppLifecycleState state) {
    if (state == AppLifecycleState.paused) {
      if (!_unlocking) _leftAt = DateTime.now();
    } else if (state == AppLifecycleState.resumed) {
      final left = _leftAt;
      _leftAt = null;
      final gone = left != null && DateTime.now().difference(left) >= widget.lockAfter;
      if (gone && _state == GateState.signedIn) {
        _navigator.currentState?.popUntil((route) => route.isFirst);
        setState(() => _state = GateState.locked);
        unawaited(_unlock());
      }
    }
  }

  Future<void> _gate() async {
    if (!await widget.security.deviceSecure()) {
      setState(() => _state = GateState.noScreenLock);
      return;
    }
    setState(() => _state = GateState.locked);
    await _unlock();
  }

  Future<void> _unlock() async {
    if (_unlocking) return;
    _unlocking = true;
    final bool unlocked;
    try {
      unlocked = await widget.security.unlock();
    } on Object {
      _unlocking = false;
      return;
    }
    _unlocking = false;
    if (!mounted || !unlocked) return;
    if (widget.session.signedIn && widget.session.tokens?.accessToken != null) {
      setState(() => _state = GateState.signedIn);
      return;
    }
    await _resume();
  }

  /// An unreachable server is not a sign-out: the sealed session stays for the next try.
  Future<void> _resume() async {
    if (mounted) setState(() => _state = GateState.checking);
    GateState next;
    try {
      next = await widget.session.resume() ? GateState.signedIn : GateState.signedOut;
    } on ApiFailure {
      next = GateState.unreachable;
    }
    if (mounted) setState(() => _state = next);
  }

  void _sessionEnded() {
    if (!mounted) return;
    _navigator.currentState?.popUntil((route) => route.isFirst);
    setState(() => _state = GateState.signedOut);
  }

  Future<bool> _stepUp() async {
    final context = _navigator.currentContext;
    if (context == null) return false;
    return await showDialog<bool>(
          context: context,
          barrierDismissible: false,
          builder: (_) => StepUpDialog(session: widget.session),
        ) ??
        false;
  }

  Widget _home() => switch (_state) {
    GateState.checking => const BrandSplash(),
    GateState.noScreenLock => const Scaffold(
      body: Center(
        child: Padding(
          padding: EdgeInsets.all(24),
          child: Text('Set a screen lock on this phone to use the Super Admin app.'),
        ),
      ),
    ),
    GateState.locked => Scaffold(
      body: Center(
        child: Column(
          mainAxisSize: MainAxisSize.min,
          children: [
            const BrandLogo(),
            const SizedBox(height: 32),
            FilledButton.icon(
              onPressed: _unlock,
              icon: const Icon(Icons.lock_open),
              label: const Text('Unlock'),
            ),
          ],
        ),
      ),
    ),
    GateState.unreachable => Scaffold(
      body: Center(
        child: Padding(
          padding: const EdgeInsets.all(24),
          child: Column(
            mainAxisSize: MainAxisSize.min,
            children: [
              const Icon(Icons.cloud_off_outlined, size: 32, color: Palette.muted),
              const SizedBox(height: 12),
              const Text(
                'The server cannot be reached. You are still signed in.',
                textAlign: TextAlign.center,
              ),
              const SizedBox(height: 12),
              FilledButton(onPressed: _resume, child: const Text('Try again')),
            ],
          ),
        ),
      ),
    ),
    GateState.signedOut => SignInPage(
      transport: widget.transport,
      identity: widget.identity,
      security: widget.security,
      session: widget.session,
      onSignedIn: () => setState(() => _state = GateState.signedIn),
    ),
    GateState.signedIn => AdminShell(services: AppServices(widget.session)),
  };

  @override
  Widget build(BuildContext context) => MaterialApp(
    title: 'STrading Super Admin',
    navigatorKey: _navigator,
    theme: adminTheme(),
    debugShowCheckedModeBanner: false,
    home: _home(),
  );
}

/// The official logo, the same size as the native launch screen.
class BrandLogo extends StatelessWidget {
  const BrandLogo({super.key});

  static const String asset = 'assets/brand/logo.png';

  @override
  Widget build(BuildContext context) => Image.asset(
    asset,
    width: 150,
    height: 150,
    gaplessPlayback: true,
    excludeFromSemantics: true,
    errorBuilder: (_, _, _) => const SizedBox.square(dimension: 150),
  );
}

/// The opening screen: the logo at once, a small progress bar only after a second, and a plain
/// note if the check is slow. Every path out of it is decided by the gate.
class BrandSplash extends StatefulWidget {
  const BrandSplash({super.key});

  @override
  State<BrandSplash> createState() => _BrandSplashState();
}

class _BrandSplashState extends State<BrandSplash> {
  Timer? _progress;
  Timer? _note;
  bool _showProgress = false;
  bool _showNote = false;

  @override
  void initState() {
    super.initState();
    _progress = Timer(const Duration(seconds: 1), () {
      if (mounted) setState(() => _showProgress = true);
    });
    _note = Timer(const Duration(seconds: 6), () {
      if (mounted) setState(() => _showNote = true);
    });
  }

  @override
  void dispose() {
    _progress?.cancel();
    _note?.cancel();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) => Scaffold(
    backgroundColor: Palette.sand,
    body: Semantics(
      container: true,
      label: 'STrading Super Admin, starting',
      excludeSemantics: true,
      child: Stack(
        children: [
          const Center(child: BrandLogo()),
          Align(
            alignment: const Alignment(0, 0.42),
            child: Column(
              mainAxisSize: MainAxisSize.min,
              children: [
                AnimatedOpacity(
                  opacity: _showProgress ? 1 : 0,
                  duration: const Duration(milliseconds: 240),
                  child: const SizedBox(
                    width: 96,
                    child: ClipRRect(
                      borderRadius: BorderRadius.all(Radius.circular(2)),
                      child: LinearProgressIndicator(
                        minHeight: 3,
                        color: Palette.cyprus,
                        backgroundColor: Palette.line,
                      ),
                    ),
                  ),
                ),
                const SizedBox(height: 12),
                AnimatedOpacity(
                  opacity: _showNote ? 1 : 0,
                  duration: const Duration(milliseconds: 240),
                  child: const Text(
                    'Taking longer than usual',
                    style: TextStyle(color: Palette.muted, fontSize: 13),
                  ),
                ),
              ],
            ),
          ),
        ],
      ),
    ),
  );
}

/// D-121: the separate action password and a fresh authenticator code, from the other device.
/// The action password is set (or changed) here with the sign-in password. The server decides.
class StepUpDialog extends StatefulWidget {
  const StepUpDialog({required this.session, super.key});

  final SessionManager session;

  @override
  State<StepUpDialog> createState() => _StepUpDialogState();
}

class _StepUpDialogState extends State<StepUpDialog> {
  final _action = TextEditingController();
  final _code = TextEditingController();
  final _signIn = TextEditingController();
  final _newAction = TextEditingController();
  final _again = TextEditingController();
  bool _setting = false;
  String? _note;
  String? _error;
  bool _busy = false;

  @override
  void dispose() {
    for (final field in [_action, _code, _signIn, _newAction, _again]) {
      field.dispose();
    }
    super.dispose();
  }

  void _clear() {
    for (final field in [_action, _code, _signIn, _newAction, _again]) {
      field.clear();
    }
  }

  Future<void> _submit() async {
    if (_setting && _newAction.text != _again.text) {
      setState(() => _error = 'The two action passwords are not the same.');
      return;
    }
    setState(() {
      _busy = true;
      _error = null;
    });
    try {
      if (_setting) {
        await widget.session.call(
          'POST',
          '/v1/admin/auth/action-password',
          body: {
            'password': _signIn.text,
            'totp_code': _code.text.trim(),
            'action_password': _newAction.text,
          },
        );
        if (mounted) {
          setState(() {
            _setting = false;
            _note =
                'Action password saved. Now enter it with the next code from your authenticator app.';
          });
        }
      } else {
        await widget.session.call(
          'POST',
          '/v1/admin/auth/step-up',
          body: {'action_password': _action.text, 'totp_code': _code.text.trim()},
        );
        if (mounted) Navigator.of(context).pop(true);
      }
    } on ApiFailure catch (failure) {
      if (!mounted) return;
      setState(() {
        if (failure.code == 'ACTION_PASSWORD_REQUIRED') {
          _setting = true;
          _note = 'First set an action password. It must be different from your sign-in password.';
        } else if (failure.code == 'VALIDATION_ERROR') {
          _error = failure.message;
        } else {
          _note = null;
          _error = 'That did not work. Check the details and try again.';
        }
      });
    } on SessionEnded {
      if (mounted) Navigator.of(context).pop(false);
    } finally {
      _clear();
      if (mounted) setState(() => _busy = false);
    }
  }

  Widget _secret(TextEditingController controller, String label) => Padding(
    padding: const EdgeInsets.only(bottom: 12),
    child: TextField(
      controller: controller,
      obscureText: true,
      enableSuggestions: false,
      autocorrect: false,
      decoration: InputDecoration(labelText: label),
    ),
  );

  @override
  Widget build(BuildContext context) => AlertDialog(
    title: Text(_setting ? 'Set your action password' : 'Verify again'),
    content: SingleChildScrollView(
      child: Column(
        mainAxisSize: MainAxisSize.min,
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          Text(
            _note ??
                (_setting
                    ? 'Confirm with your sign-in password and an authenticator code.'
                    : 'Enter your action password and the code from your authenticator app.'),
          ),
          const SizedBox(height: 12),
          if (_setting) ...[
            _secret(_signIn, 'Sign-in password'),
            _secret(_newAction, 'New action password'),
            _secret(_again, 'New action password again'),
          ] else
            _secret(_action, 'Action password'),
          TextField(
            controller: _code,
            keyboardType: TextInputType.number,
            maxLength: 6,
            decoration: const InputDecoration(
              labelText: '6-digit code from your authenticator app',
            ),
          ),
          if (_error != null)
            Text(_error!, style: TextStyle(color: Theme.of(context).colorScheme.error)),
          if (!_setting)
            Align(
              alignment: Alignment.centerLeft,
              child: TextButton(
                onPressed: _busy
                    ? null
                    : () => setState(() {
                        _setting = true;
                        _note = null;
                        _error = null;
                      }),
                child: const Text('Set or change the action password'),
              ),
            ),
        ],
      ),
    ),
    actions: [
      TextButton(
        onPressed: _busy ? null : () => Navigator.of(context).pop(false),
        child: const Text('Cancel'),
      ),
      FilledButton(onPressed: _busy ? null : _submit, child: Text(_setting ? 'Save' : 'Verify')),
    ],
  );
}
