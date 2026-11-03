/// Super Admin recovery (owner D-082 item 3, D-105 items 8 and 10): the registered phone and both
/// trusted Google accounts, then the server's 24-hour wait. It needs no session and no old device,
/// so a replacement phone can do it. Only the server grants anything here.
///
/// The one-time completion token is sealed by the Keystore during the wait and removed after
/// completion, expiry or cancellation. It is never shown, logged or sent anywhere but the server.
/// If it is lost with a phone, the server closes the old request when its window ends and a new
/// recovery can start from the trusted factors.
library;

import 'dart:convert';

import 'package:flutter/material.dart';

import '../core/api_client.dart';
import '../core/identity.dart';
import '../core/platform_security.dart';
import 'flow_steps.dart';

const String _sealedRecovery = 'recovery.pending';

const Map<String, String> recoveryOperations = {
  'RESET_PASSWORD': 'Forgot password',
  'RECOVER_USERNAME': 'Forgot username',
  'RESET_AUTHENTICATOR': 'Lost authenticator',
  'CHANGE_PHONE': 'Change phone',
  'CHANGE_PRIMARY_GMAIL': 'Change primary Gmail',
  'CHANGE_SECONDARY_GMAIL': 'Change secondary Gmail',
};

/// D-120: a forgotten password or username has two ways, each ending with the authenticator.
const Map<String, String> recoveryMethods = {
  'PHONE': 'Phone number and authenticator code',
  'GMAIL': 'Gmail and authenticator code',
};
const Set<String> _methodOperations = {'RESET_PASSWORD', 'RECOVER_USERNAME'};

class PendingRecovery {
  const PendingRecovery(this.id, this.token, this.operation, this.effectiveAt, this.closesAt);

  factory PendingRecovery.fromSealed(String sealed) {
    final data = jsonDecode(sealed) as Map<String, dynamic>;
    return PendingRecovery(
      data['i'] as String,
      data['t'] as String,
      data['o'] as String,
      DateTime.parse(data['e'] as String),
      DateTime.parse(data['c'] as String),
    );
  }

  final String id;
  final String token;
  final String operation;
  final DateTime effectiveAt;
  final DateTime closesAt;

  String toSealed() => jsonEncode({
    'i': id,
    't': token,
    'o': operation,
    'e': effectiveAt.toIso8601String(),
    'c': closesAt.toIso8601String(),
  });
}

/// Reads the sealed request and removes it once its window has closed.
Future<PendingRecovery?> loadPendingRecovery(PlatformSecurity security, {DateTime? now}) async {
  final sealed = await security.get(_sealedRecovery);
  if (sealed == null) return null;
  try {
    final pending = PendingRecovery.fromSealed(sealed);
    if ((now ?? DateTime.now()).isAfter(pending.closesAt)) {
      await security.delete(_sealedRecovery);
      return null;
    }
    return pending;
  } on Object {
    await security.delete(_sealedRecovery);
    return null;
  }
}

class RecoveryPage extends StatefulWidget {
  const RecoveryPage({
    required this.transport,
    required this.identity,
    required this.security,
    super.key,
  });

  final ApiTransport transport;
  final IdentityProviders identity;
  final PlatformSecurity security;

  @override
  State<RecoveryPage> createState() => _RecoveryPageState();
}

class _RecoveryPageState extends State<RecoveryPage> {
  String _operation = 'RESET_PASSWORD';
  String _method = 'PHONE';

  bool get _hasMethods => _methodOperations.contains(_operation);
  final _password = TextEditingController();
  final _code = TextEditingController();
  String? _flow;
  String? _next;
  bool _proven = false;
  String? _secret;
  PendingRecovery? _pending;
  String? _result;
  String? _error;
  bool _busy = false;

  @override
  void initState() {
    super.initState();
    _loadPending();
  }

  Future<void> _loadPending() async {
    final pending = await loadPendingRecovery(widget.security);
    if (mounted) setState(() => _pending = pending);
  }

  @override
  void dispose() {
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

  Future<void> _begin() => _run(() async {
    final data = await widget.transport.send(
      'POST',
      '/v1/admin/recovery',
      body: {'operation': _operation, if (_hasMethods) 'method': _method},
    );
    setState(() {
      _flow = data['flow_token'] as String;
      _next = nextStepOf(data);
    });
  });

  Future<void> _advanced(String? next) async {
    // The server's last step of a lost authenticator is the new authenticator itself: this screen
    // creates it and confirms its first code with the request.
    final enrol = next == 'TOTP_ENROLMENT';
    setState(() {
      _next = next;
      _proven = next == null || enrol;
    });
    if (enrol) {
      await _run(() async {
        final data = await widget.transport.send(
          'POST',
          '/v1/admin/auth/flow/authenticator',
          body: {'flow_token': _flow},
        );
        setState(() => _secret = data['secret'] as String?);
      });
    }
  }

  Future<void> _request() => _run(() async {
    final data = await widget.transport.send(
      'POST',
      '/v1/admin/recovery/request',
      body: {
        'flow_token': _flow,
        if (_operation == 'RESET_PASSWORD') 'new_password': _password.text,
        if (_operation == 'RESET_AUTHENTICATOR') 'totp_code': _code.text.trim(),
      },
    );
    _password.clear();
    final pending = PendingRecovery(
      data['recovery_id'] as String,
      data['completion_token'] as String,
      data['operation'] as String,
      DateTime.parse(data['effective_at'] as String),
      DateTime.parse(data['complete_before'] as String),
    );
    await widget.security.put(_sealedRecovery, pending.toSealed());
    setState(() {
      _pending = pending;
      _flow = null;
      _proven = false;
      _secret = null;
    });
  });

  /// Forgets the saved request on this phone (it was cancelled from a signed-in session, or the
  /// owner wants a different one). The server keeps its own record; a still-pending request
  /// there blocks a new one until it is cancelled or expires.
  Future<void> _discardPending() async {
    await widget.security.delete(_sealedRecovery);
    if (mounted) setState(() => _pending = null);
  }

  Future<void> _complete() => _run(() async {
    final pending = _pending;
    if (pending == null) return;
    try {
      final data = await widget.transport.send(
        'POST',
        '/v1/admin/recovery/${Uri.encodeComponent(pending.id)}/complete',
        body: {'completion_token': pending.token},
      );
      await widget.security.delete(_sealedRecovery);
      setState(() {
        _pending = null;
        final username = data['username'] as String?;
        _result = username == null
            ? 'Recovery complete. Sign in with your new details.'
            : 'Recovery complete. Your username is $username.';
      });
    } on ApiFailure catch (failure) {
      if (failure.code == 'ADMIN_FLOW_INVALID') {
        await widget.security.delete(_sealedRecovery);
        setState(() {
          _pending = null;
          _result =
              'This request was cancelled or has expired. You can start a new recovery below.';
        });
        return;
      }
      rethrow;
    }
  });

  @override
  Widget build(BuildContext context) {
    final pending = _pending;
    return Scaffold(
      appBar: AppBar(title: const Text('Account recovery')),
      body: SafeArea(
        child: SingleChildScrollView(
          padding: const EdgeInsets.all(16),
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              if (_result != null) ...[Text(_result!), const SizedBox(height: 16)],
              if (pending != null) ...[
                Text(
                  '${recoveryOperations[pending.operation] ?? 'Recovery'} requested',
                  style: Theme.of(context).textTheme.titleLarge,
                ),
                const SizedBox(height: 8),
                Text('Reference ${pending.id}', style: Theme.of(context).textTheme.bodySmall),
                const SizedBox(height: 16),
                Text(
                  'For your security, the change can be completed from ${readableMoment(pending.effectiveAt)}.',
                ),
                const SizedBox(height: 8),
                Text(
                  'Complete it before ${readableMoment(pending.closesAt)}, or the request will expire.',
                ),
                const SizedBox(height: 8),
                const Text('Until then, keep signing in with your current details.'),
                const SizedBox(height: 16),
                FilledButton(
                  onPressed: _busy ? null : _complete,
                  child: const Text('Complete recovery'),
                ),
                const SizedBox(height: 8),
                TextButton(
                  onPressed: _busy ? null : _discardPending,
                  child: const Text('Start a new recovery instead'),
                ),
              ] else if (_flow == null) ...[
                const Text(
                  'For your security, every recovery takes effect 24 hours after you request it, '
                  'and every signed-in session and device is then signed out.',
                ),
                const SizedBox(height: 16),
                DropdownButtonFormField<String>(
                  isExpanded: true,
                  value: _operation,
                  decoration: const InputDecoration(labelText: 'What do you need to recover?'),
                  items: [
                    for (final entry in recoveryOperations.entries)
                      DropdownMenuItem(value: entry.key, child: Text(entry.value)),
                  ],
                  onChanged: (value) => setState(() => _operation = value ?? _operation),
                ),
                const SizedBox(height: 16),
                if (_hasMethods) ...[
                  Text('How do you want to verify?', style: Theme.of(context).textTheme.titleSmall),
                  const SizedBox(height: 4),
                  for (final entry in recoveryMethods.entries)
                    RadioListTile<String>(
                      contentPadding: EdgeInsets.zero,
                      value: entry.key,
                      groupValue: _method,
                      onChanged: (value) => setState(() => _method = value ?? _method),
                      title: Text(entry.value),
                    ),
                ] else
                  const Text(
                    'You need your registered phone number and both trusted Google accounts.',
                  ),
                const SizedBox(height: 16),
                FilledButton(onPressed: _busy ? null : _begin, child: const Text('Continue')),
              ] else if (!_proven)
                FactorStep(
                  key: ValueKey(_next),
                  step: _next ?? '',
                  flowToken: _flow!,
                  transport: widget.transport,
                  identity: widget.identity,
                  onAdvanced: _advanced,
                )
              else ...[
                if (_operation == 'RESET_PASSWORD')
                  TextField(
                    controller: _password,
                    obscureText: true,
                    enableSuggestions: false,
                    autocorrect: false,
                    decoration: const InputDecoration(
                      labelText: 'New password',
                      helperText: 'At least 12 characters. Do not reuse your current password.',
                    ),
                  ),
                if (_secret != null) ...[
                  const Text(
                    'Add this setup key to your authenticator app, then enter the code it shows:',
                  ),
                  const SizedBox(height: 8),
                  SelectableText(_secret!, style: Theme.of(context).textTheme.titleMedium),
                  const SizedBox(height: 16),
                ],
                if (_operation == 'RESET_AUTHENTICATOR')
                  TextField(
                    controller: _code,
                    keyboardType: TextInputType.number,
                    decoration: const InputDecoration(
                      labelText: '6-digit code',
                      helperText: 'The code currently shown in your authenticator app.',
                    ),
                  ),
                const SizedBox(height: 16),
                FilledButton(
                  onPressed: _busy ? null : _request,
                  child: const Text('Request recovery'),
                ),
              ],
              if (_busy)
                const Padding(padding: EdgeInsets.all(12), child: LinearProgressIndicator()),
              if (_error != null)
                Padding(
                  padding: const EdgeInsets.only(top: 12),
                  child: Text(
                    _error!,
                    style: TextStyle(color: Theme.of(context).colorScheme.error),
                  ),
                ),
            ],
          ),
        ),
      ),
    );
  }
}
