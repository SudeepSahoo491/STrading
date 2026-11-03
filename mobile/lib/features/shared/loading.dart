/// The screen-level async pattern (state spec §1: INITIAL · LOADING · SUCCESS · EMPTY ·
/// ERROR · RETRY) for one value and for cursor-paged lists. Notifiers keep explicit
/// state and never throw, so a failure is shown to the user with Retry instead of
/// being retried silently. A refresh that overtakes an older request wins: late
/// answers of the older request are dropped.
library;

import 'dart:async';

import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../core/network/api_failure.dart';

enum LoadPhase { loading, ready, failed }

/// One server value.
class Loadable<T> {
  const Loadable({this.phase = LoadPhase.loading, this.value, this.failure});

  final LoadPhase phase;
  final T? value;
  final ApiFailure? failure;
}

/// Loads one value when first read and on [refresh].
abstract class LoadNotifier<T> extends Notifier<Loadable<T>> {
  int _generation = 0;

  Future<T> fetch();

  /// Called at the start of [build]; subclasses watch their scope here (the account).
  bool prepare() => true;

  @override
  Loadable<T> build() {
    _generation++;
    if (!prepare()) return const Loadable(phase: LoadPhase.ready);
    scheduleMicrotask(refresh);
    return Loadable<T>();
  }

  Future<void> refresh() async {
    final generation = ++_generation;
    if (state.phase == LoadPhase.failed) state = Loadable<T>(value: state.value);
    try {
      final value = await fetch();
      if (ref.mounted && generation == _generation) state = Loadable(phase: LoadPhase.ready, value: value);
    } on ApiFailure catch (failure) {
      if (ref.mounted && generation == _generation) {
        state = Loadable(phase: LoadPhase.failed, value: state.value, failure: failure);
      }
    }
  }
}

/// One page of a cursor-paged list, with optional page metadata (for example the
/// review summary or the discovery price bands).
class PageOf<T, M> {
  const PageOf({required this.items, required this.nextCursor, this.meta});

  final List<T> items;
  final String? nextCursor;
  final M? meta;
}

class PagedState<T, M> {
  const PagedState({
    this.phase = LoadPhase.loading,
    this.items = const [],
    this.nextCursor,
    this.meta,
    this.failure,
    this.loadingMore = false,
    this.moreFailure,
  });

  final LoadPhase phase;
  final List<T> items;
  final String? nextCursor;
  final M? meta;
  final ApiFailure? failure;
  final bool loadingMore;

  /// A failed next page: the list stays and shows "Couldn't load more · Retry".
  final ApiFailure? moreFailure;

  bool get hasMore => nextCursor != null;

  bool get isEmpty => phase == LoadPhase.ready && items.isEmpty;

  PagedState<T, M> copyWith({
    LoadPhase? phase,
    List<T>? items,
    String? Function()? nextCursor,
    M? Function()? meta,
    ApiFailure? Function()? failure,
    bool? loadingMore,
    ApiFailure? Function()? moreFailure,
  }) => PagedState(
    phase: phase ?? this.phase,
    items: items ?? this.items,
    nextCursor: nextCursor == null ? this.nextCursor : nextCursor(),
    meta: meta == null ? this.meta : meta(),
    failure: failure == null ? this.failure : failure(),
    loadingMore: loadingMore ?? this.loadingMore,
    moreFailure: moreFailure == null ? this.moreFailure : moreFailure(),
  );
}

/// A cursor-paged list: the first page when first read, the next page on [loadMore],
/// everything again on [refresh] (pull-to-refresh re-queries the server).
abstract class PagedNotifier<T, M> extends Notifier<PagedState<T, M>> {
  int _generation = 0;
  M? _lastMeta;

  Future<PageOf<T, M>> fetchPage(String? cursor);

  /// Keep the last page metadata while a new query loads (the discovery price bands
  /// stay visible while a band change reloads the list).
  bool get keepsMetaOnRebuild => false;

  /// Called at the start of [build]; returning false leaves the list empty (no
  /// signed-in account).
  bool prepare() => true;

  /// A stable identity for an item, or null when items are not deduplicated. With a key,
  /// a next page never repeats an item already in the list.
  Object? keyOf(T item) => null;

  List<T> _append(List<T> current, List<T> next) {
    if (next.isEmpty) return current;
    if (keyOf(next.first) == null) return [...current, ...next];
    final seen = {for (final item in current) keyOf(item)};
    return [...current, ...next.where((item) => seen.add(keyOf(item)))];
  }

  @override
  PagedState<T, M> build() {
    _generation++;
    final meta = keepsMetaOnRebuild ? _lastMeta : null;
    if (!prepare()) return PagedState(phase: LoadPhase.ready, meta: meta);
    scheduleMicrotask(refresh);
    return PagedState<T, M>(meta: meta);
  }

  Future<void> refresh() async {
    final generation = ++_generation;
    if (state.phase == LoadPhase.failed) state = state.copyWith(phase: LoadPhase.loading, failure: () => null);
    try {
      final page = await fetchPage(null);
      if (!ref.mounted || generation != _generation) return;
      _lastMeta = page.meta ?? _lastMeta;
      state = PagedState(phase: LoadPhase.ready, items: page.items, nextCursor: page.nextCursor, meta: page.meta);
    } on ApiFailure catch (failure) {
      if (!ref.mounted || generation != _generation) return;
      state = state.copyWith(phase: LoadPhase.failed, failure: () => failure, loadingMore: false);
    }
  }

  Future<void> loadMore() async {
    final current = state;
    if (current.phase != LoadPhase.ready || !current.hasMore || current.loadingMore) return;
    final generation = _generation;
    state = current.copyWith(loadingMore: true, moreFailure: () => null);
    try {
      final page = await fetchPage(current.nextCursor);
      if (!ref.mounted || generation != _generation) return;
      state = state.copyWith(
        items: _append(state.items, page.items),
        nextCursor: () => page.nextCursor,
        meta: () => page.meta ?? state.meta,
        loadingMore: false,
      );
    } on ApiFailure catch (failure) {
      if (!ref.mounted || generation != _generation) return;
      state = state.copyWith(loadingMore: false, moreFailure: () => failure);
    }
  }
}
