/// The D-082 sign-in: username and password, then phone OTP, then the primary Google account, then
/// the authenticator code (from a separate device, D-105 item 10) with the device key.
library;

import 'package:flutter/material.dart';

import '../core/api_client.dart';
import '../core/identity.dart';
import '../core/platform_security.dart';
import '../core/proofs.dart';
import '../core/session.dart';
import 'flow_steps.dart';
import 'recovery_page.dart';

class SignInPage extends StatefulWidget {
  const SignInPage({
    required this.transport,
    required this.identity,
    required this.security,
    required this.session,
    required this.onSignedIn,
    super.key,
  });

  final ApiTransport transport;
  final IdentityProviders identity;
  final PlatformSecurity security;
  final SessionManager session;
  final VoidCallback onSignedIn;

  @override
  State<SignInPage> createState() => _SignInPageState();
}

class _SignInPageState extends State<SignInPage> {
  final _username = TextEditingController();
  final _password = TextEditingController();
  final _code = TextEditingController();
  String? _flow;
  String? _next;
  bool _factorsDone = false;
  String? _error;
  bool _busy = false;

  @override
  void dispose() {
    _username.dispose();
    _password.dispose();
    _code.dispose();
    super.dispose();
  }

  Future<void> _run(Future<void> Function() action) async {
    setState(() {
      _busy = true;
      _error = null;
    });
    try {
      await action();
    } on Object catch (error) {
      if (mounted) setState(() => _error = friendly(error));
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  Future<void> _start() => _run(() async {
    final data = await widget.transport.send(
      'POST',
      '/v1/admin/auth/login',
      body: {'username': _username.text.trim(), 'password': _password.text},
    );
    _password.clear();
    setState(() {
      _flow = data['flow_token'] as String;
      _next = nextStepOf(data);
    });
  });

  Future<Map<String, dynamic>> _complete(String flow) async {
    final key = await widget.security.deviceKey();
    final proof = await widget.security.sign(registrationMessage(flow, decodeKey(key.publicKey)));
    return widget.transport.send(
      'POST',
      '/v1/admin/auth/android/login/complete',
      body: {
        'flow_token': flow,
        'totp_code': _code.text.trim(),
        'public_key': key.publicKey,
        'key_proof': proof,
        'key_security_level': key.securityLevel,
      },
    );
  }

  Future<void> _finish() => _run(() async {
    final flow = _flow;
    if (flow == null) return;
    Map<String, dynamic> data;
    try {
      data = await _complete(flow);
    } on ApiFailure catch (failure) {
      if (failure.code != 'ADMIN_DEVICE_REVOKED') rethrow;
      // This phone's old key was revoked. A new key is a new device; every factor still counts.
      await widget.security.deleteDeviceKey();
      data = await _complete(flow);
    }
    await widget.session.adopt(SessionTokens.fromServer(data['tokens'] as Map<String, dynamic>));
    widget.onSignedIn();
  });

  void _advanced(String? next) => setState(() {
    _next = next;
    _factorsDone = next == null;
  });

  @override
  Widget build(BuildContext context) => Scaffold(
    appBar: AppBar(title: const Text('Super Admin sign-in')),
    body: SafeArea(
      child: SingleChildScrollView(
        padding: const EdgeInsets.all(16),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            if (_flow == null) ...[
              TextField(
                controller: _username,
                autocorrect: false,
                decoration: const InputDecoration(labelText: 'Username'),
              ),
              const SizedBox(height: 12),
              TextField(
                controller: _password,
                obscureText: true,
                enableSuggestions: false,
                autocorrect: false,
                decoration: const InputDecoration(labelText: 'Password'),
              ),
              const SizedBox(height: 16),
              FilledButton(onPressed: _busy ? null : _start, child: const Text('Continue')),
            ] else if (_factorsDone) ...[
              Text('Authenticator code', style: Theme.of(context).textTheme.titleLarge),
              const SizedBox(height: 8),
              const Text('Enter the 6-digit code shown in your authenticator app.'),
              const SizedBox(height: 12),
              TextField(
                controller: _code,
                keyboardType: TextInputType.number,
                maxLength: 6,
                decoration: const InputDecoration(labelText: '6-digit code'),
              ),
              const SizedBox(height: 8),
              FilledButton(onPressed: _busy ? null : _finish, child: const Text('Sign in')),
            ] else
              FactorStep(
                key: ValueKey(_next),
                step: _next ?? '',
                flowToken: _flow!,
                transport: widget.transport,
                identity: widget.identity,
                onAdvanced: _advanced,
              ),
            if (_busy) const Padding(padding: EdgeInsets.all(12), child: LinearProgressIndicator()),
            if (_error != null)
              Padding(
                padding: const EdgeInsets.only(top: 12),
                child: Text(_error!, style: TextStyle(color: Theme.of(context).colorScheme.error)),
              ),
            const SizedBox(height: 24),
            TextButton(
              onPressed: () => Navigator.of(context).push(
                MaterialPageRoute<void>(
                  builder: (_) => RecoveryPage(
                    transport: widget.transport,
                    identity: widget.identity,
                    security: widget.security,
                  ),
                ),
              ),
              child: const Text('Forgot your username or password?'),
            ),
          ],
        ),
      ),
    ),
  );
}
