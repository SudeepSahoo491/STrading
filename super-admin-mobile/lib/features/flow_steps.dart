/// The shared factor steps of sign-in and recovery. The server's `next_step` drives the screen; a
/// step cannot be skipped here or there. Bootstrap and invitation acceptance are not in this app.
library;

import 'dart:convert';

import 'package:flutter/material.dart';

import '../core/api_client.dart';
import '../core/identity.dart';

class FlowState {
  const FlowState(this.token, this.nextStep);

  final String token;
  final String? nextStep;
}

String? nextStepOf(Map<String, dynamic> data) => data['next_step'] as String?;

const List<String> _months = [
  'Jan',
  'Feb',
  'Mar',
  'Apr',
  'May',
  'Jun',
  'Jul',
  'Aug',
  'Sep',
  'Oct',
  'Nov',
  'Dec',
];

/// A date and time as people read them, in the phone's own time: "3 Nov 2026, 2:55 PM".
String readableMoment(DateTime moment) {
  final local = moment.toLocal();
  final hour = local.hour % 12 == 0 ? 12 : local.hour % 12;
  final minute = local.minute.toString().padLeft(2, '0');
  final half = local.hour < 12 ? 'AM' : 'PM';
  return '${local.day} ${_months[local.month - 1]} ${local.year}, $hour:$minute $half';
}

/// The server's safe message. Request IDs stay in the server's logs and are never shown.
String friendly(Object error) => switch (error) {
  ApiFailure(offline: true) => 'You are offline. Try again when connected.',
  ApiFailure(:final message) => message,
  IdentityFailure(:final message) => message,
  _ => 'Something went wrong. Please try again.',
};

/// Proves one Firebase factor and returns the server's next step.
class FactorStep extends StatefulWidget {
  const FactorStep({
    required this.step,
    required this.flowToken,
    required this.transport,
    required this.identity,
    required this.onAdvanced,
    super.key,
  });

  final String step;
  final String flowToken;
  final ApiTransport transport;
  final IdentityProviders identity;
  final ValueChanged<String?> onAdvanced;

  @override
  State<FactorStep> createState() => _FactorStepState();
}

class _FactorStepState extends State<FactorStep> {
  final _phone = TextEditingController();
  final _code = TextEditingController();
  final _email = TextEditingController();
  PhoneChallenge? _challenge;
  String? _error;
  bool _busy = false;

  bool get _isPhone => widget.step == 'PHONE' || widget.step == 'NEW_PHONE';

  bool get _isAuthenticator => widget.step == 'AUTHENTICATOR';

  String get _title => switch (widget.step) {
    'PHONE' => 'Registered phone number',
    'NEW_PHONE' => 'New phone number',
    'GOOGLE_PRIMARY' => 'Primary Google account',
    'GOOGLE_SECONDARY' => 'Secondary Google account',
    'NEW_GOOGLE' => 'New Google account',
    'GOOGLE_ANY' => 'Trusted Google account',
    'AUTHENTICATOR' => 'Authenticator code',
    _ => 'Verification',
  };

  @override
  void dispose() {
    for (final controller in [_phone, _code, _email]) {
      controller.dispose();
    }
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

  Future<void> _send() => _run(() async {
    final number = _phone.text.trim();
    final challenge = await widget.identity.sendPhoneCode(
      number.startsWith('+') ? number : '+91$number',
    );
    if (mounted) setState(() => _challenge = challenge);
  });

  Future<void> _confirm() => _run(() async {
    final challenge = _challenge;
    if (challenge == null) return;
    final token = await challenge.confirm(_code.text.trim());
    final data = await widget.transport.send(
      'POST',
      '/v1/admin/auth/flow/phone',
      body: {'flow_token': widget.flowToken, 'firebase_id_token': token},
    );
    widget.onAdvanced(nextStepOf(data));
  });

  Future<void> _google() => _run(() async {
    final token = await widget.identity.googleIdToken(
      local: widget.identity.localGoogle ? LocalGoogleAccount.fromEmail(_email.text) : null,
    );
    final data = await widget.transport.send(
      'POST',
      '/v1/admin/auth/flow/google',
      body: {'flow_token': widget.flowToken, 'google_id_token': token},
    );
    widget.onAdvanced(nextStepOf(data));
  });

  /// D-120: a code from the current authenticator, as a recovery step.
  Future<void> _authenticator() => _run(() async {
    final data = await widget.transport.send(
      'POST',
      '/v1/admin/auth/flow/authenticator-code',
      body: {'flow_token': widget.flowToken, 'totp_code': _code.text.trim()},
    );
    widget.onAdvanced(nextStepOf(data));
  });

  @override
  Widget build(BuildContext context) => Column(
    crossAxisAlignment: CrossAxisAlignment.stretch,
    children: [
      Text(_title, style: Theme.of(context).textTheme.titleLarge),
      const SizedBox(height: 16),
      if (_isPhone && _challenge == null) ...[
        TextField(
          controller: _phone,
          keyboardType: TextInputType.phone,
          decoration: const InputDecoration(
            labelText: 'Phone number',
            helperText: 'Your registered number, for example +91 98765 43210.',
          ),
        ),
        const SizedBox(height: 16),
        FilledButton(onPressed: _busy ? null : _send, child: const Text('Send code')),
      ],
      if (_isPhone && _challenge != null) ...[
        TextField(
          controller: _code,
          keyboardType: TextInputType.number,
          decoration: const InputDecoration(
            labelText: 'Verification code',
            helperText: 'Enter the 6-digit code sent to your phone by SMS.',
          ),
        ),
        const SizedBox(height: 16),
        FilledButton(onPressed: _busy ? null : _confirm, child: const Text('Verify')),
      ],
      if (_isAuthenticator) ...[
        TextField(
          controller: _code,
          keyboardType: TextInputType.number,
          maxLength: 6,
          decoration: const InputDecoration(
            labelText: '6-digit code',
            helperText: 'The code currently shown in your authenticator app.',
          ),
        ),
        const SizedBox(height: 8),
        FilledButton(onPressed: _busy ? null : _authenticator, child: const Text('Verify')),
      ],
      if (!_isPhone && !_isAuthenticator) ...[
        if (widget.identity.localGoogle) ...[
          Text(
            'Local test build: type the Gmail address. The live app opens Google sign-in instead.',
            style: Theme.of(context).textTheme.bodySmall,
          ),
          const SizedBox(height: 12),
          TextField(
            controller: _email,
            autocorrect: false,
            keyboardType: TextInputType.emailAddress,
            decoration: const InputDecoration(labelText: 'Gmail address'),
          ),
          const SizedBox(height: 16),
        ],
        FilledButton(onPressed: _busy ? null : _google, child: const Text('Continue with Google')),
      ],
      if (_busy) const Padding(padding: EdgeInsets.all(12), child: LinearProgressIndicator()),
      if (_error != null)
        Padding(
          padding: const EdgeInsets.only(top: 12),
          child: Text(_error!, style: TextStyle(color: Theme.of(context).colorScheme.error)),
        ),
    ],
  );
}

/// Base64 decoding helper for the device key.
List<int> decodeKey(String value) => base64.decode(value);
