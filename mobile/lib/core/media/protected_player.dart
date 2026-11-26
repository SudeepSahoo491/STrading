/// The native player for delivered video and audio (owner decision D-099), over
/// `com.strading.app/player`. It plays only from the protected store, decrypting chunk by
/// chunk in memory, so seeking works offline and no plaintext file exists. There is no
/// network source, casting, picture-in-picture, media session or background playback; the
/// screen pauses it when the app leaves the foreground.
library;

import 'dart:async';

import 'package:flutter/foundation.dart';
import 'package:flutter/services.dart';

import 'protected_store.dart';

@immutable
class PlayerState {
  const PlayerState({
    this.ready = false,
    this.buffering = true,
    this.ended = false,
    this.playing = false,
    this.position = Duration.zero,
    this.duration = Duration.zero,
    this.width = 0,
    this.height = 0,
    this.failed = false,
  });

  final bool ready;
  final bool buffering;
  final bool ended;
  final bool playing;
  final Duration position;
  final Duration duration;
  final int width;
  final int height;
  final bool failed;

  double get aspectRatio => width > 0 && height > 0 ? width / height : 16 / 9;
}

/// Creates native players; replaceable in tests.
abstract interface class ProtectedPlayerFactory {
  Future<ProtectedPlayer> create({
    required String account,
    required String licence,
    required int index,
    required bool video,
  });
}

abstract interface class ProtectedPlayer {
  /// The Flutter texture showing the video, or null for audio.
  int? get textureId;

  ValueListenable<PlayerState> get state;

  Future<void> play();

  Future<void> pause();

  Future<void> seekTo(Duration position);

  Future<void> dispose();
}

class NativeProtectedPlayerFactory implements ProtectedPlayerFactory {
  const NativeProtectedPlayerFactory({MethodChannel? channel}) : _channel = channel ?? const MethodChannel(channelName);

  static const String channelName = 'com.strading.app/player';

  final MethodChannel _channel;

  @override
  Future<ProtectedPlayer> create({
    required String account,
    required String licence,
    required int index,
    required bool video,
  }) async {
    final Map<Object?, Object?> created;
    try {
      created = (await _channel.invokeMethod<Map<Object?, Object?>>('create', {
        'account': account,
        'licence': licence,
        'index': index,
        'video': video,
      }))!;
    } on PlatformException {
      throw const ProtectedStoreFailure(ProtectedStoreFailureKind.tampered);
    }
    final id = (created['playerId']! as num).toInt();
    final texture = (created['textureId']! as num).toInt();
    return _NativePlayer(_channel, id, texture < 0 ? null : texture);
  }
}

/// Plays a Customer Care tutorial video from its short-lived https link (owner D-155), on the
/// same native player; nothing is cached or saved. Replaceable in tests.
abstract interface class StreamPlayerFactory {
  Future<ProtectedPlayer> stream(String url);
}

class NativeStreamPlayerFactory implements StreamPlayerFactory {
  const NativeStreamPlayerFactory({MethodChannel? channel})
    : _channel = channel ?? const MethodChannel(NativeProtectedPlayerFactory.channelName);

  final MethodChannel _channel;

  @override
  Future<ProtectedPlayer> stream(String url) async {
    final created = (await _channel.invokeMethod<Map<Object?, Object?>>('createStream', {'url': url}))!;
    final id = (created['playerId']! as num).toInt();
    final texture = (created['textureId']! as num).toInt();
    return _NativePlayer(_channel, id, texture < 0 ? null : texture);
  }
}

class _NativePlayer implements ProtectedPlayer {
  _NativePlayer(this._channel, this._id, this.textureId) {
    _events = EventChannel('${NativeProtectedPlayerFactory.channelName}/events/$_id').receiveBroadcastStream().listen(
      _onEvent,
      onError: (_) => _state.value = const PlayerState(failed: true, buffering: false),
    );
  }

  final MethodChannel _channel;
  final int _id;
  @override
  final int? textureId;
  final ValueNotifier<PlayerState> _state = ValueNotifier(const PlayerState());
  StreamSubscription<Object?>? _events;
  bool _disposed = false;

  @override
  ValueListenable<PlayerState> get state => _state;

  void _onEvent(Object? event) {
    if (event is! Map<Object?, Object?>) return;
    if (event['event'] == 'error') {
      _state.value = const PlayerState(failed: true, buffering: false);
      return;
    }
    final state = event['state'];
    _state.value = PlayerState(
      ready: state == 'ready' || state == 'ended',
      buffering: state == 'buffering' || state == 'idle',
      ended: state == 'ended',
      playing: event['playing'] == true,
      position: Duration(milliseconds: (event['position'] as num? ?? 0).toInt()),
      duration: Duration(milliseconds: (event['duration'] as num? ?? 0).toInt()),
      width: (event['width'] as num? ?? 0).toInt(),
      height: (event['height'] as num? ?? 0).toInt(),
    );
  }

  Future<void> _invoke(String method, [Map<String, Object?> extra = const {}]) async {
    if (_disposed) return;
    await _channel.invokeMethod<void>(method, {'playerId': _id, ...extra});
  }

  @override
  Future<void> play() => _invoke('play');

  @override
  Future<void> pause() => _invoke('pause');

  @override
  Future<void> seekTo(Duration position) => _invoke('seekTo', {'ms': position.inMilliseconds});

  @override
  Future<void> dispose() async {
    if (_disposed) return;
    await _invoke('dispose');
    _disposed = true;
    await _events?.cancel();
    _state.dispose();
  }
}
