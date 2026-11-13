/// Screen protection and sensitive copying (D-019, D-071; UI_SPEC global rules).
///
/// `FLAG_SECURE` blocks screenshots and screen recording on the Owned Things viewer,
/// the payment instruction and evidence screens. [SecureScreen] turns it on while
/// any protected screen is visible (reference counted, so nested or overlapping
/// screens never switch it off early). TalkBack keeps working.
library;

import 'dart:async';

import 'package:flutter/services.dart';
import 'package:flutter/widgets.dart';

class PlatformSecurity {
  PlatformSecurity({MethodChannel? channel}) : _channel = channel ?? const MethodChannel(channelName);

  static const String channelName = 'com.strading.app/platform_security';

  final MethodChannel _channel;
  int _secureHolders = 0;

  int get secureHolders => _secureHolders;

  Future<void> acquireSecure() async {
    _secureHolders++;
    if (_secureHolders == 1) {
      await _channel.invokeMethod<void>('setSecure', {'enabled': true});
    }
  }

  Future<void> releaseSecure() async {
    if (_secureHolders == 0) return;
    _secureHolders--;
    if (_secureHolders == 0) {
      await _channel.invokeMethod<void>('setSecure', {'enabled': false});
    }
  }

  /// Copies [text] and marks the clip sensitive on Android 13+ (account numbers,
  /// UPI IDs). The value is never logged.
  Future<void> copySensitive(String text) => _channel.invokeMethod<void>('copySensitive', {'text': text});
}

/// Wrap a protected screen in this widget.
class SecureScreen extends StatefulWidget {
  const SecureScreen({required this.security, required this.child, super.key});

  final PlatformSecurity security;
  final Widget child;

  @override
  State<SecureScreen> createState() => _SecureScreenState();
}

class _SecureScreenState extends State<SecureScreen> {
  @override
  void initState() {
    super.initState();
    unawaited(widget.security.acquireSecure());
  }

  @override
  void dispose() {
    unawaited(widget.security.releaseSecure());
    super.dispose();
  }

  @override
  Widget build(BuildContext context) => widget.child;
}
