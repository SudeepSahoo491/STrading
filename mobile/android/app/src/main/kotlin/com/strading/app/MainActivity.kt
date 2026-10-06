package com.strading.app

import android.content.ClipData
import android.content.ClipDescription
import android.content.ClipboardManager
import android.content.Context
import android.os.Build
import android.os.PersistableBundle
import android.view.WindowManager
import io.flutter.embedding.android.FlutterActivity
import io.flutter.embedding.engine.FlutterEngine
import io.flutter.plugin.common.MethodChannel

/**
 * The only activity of the STrading consumer app. It exposes one narrow platform
 * channel for the security features Flutter cannot reach on its own:
 *
 * - `setSecure`: FLAG_SECURE on screens that show Owned Things content, payment
 *   instructions or evidence (D-019, UI_SPEC global rules); it blocks screenshots
 *   and screen recording.
 * - `copySensitive`: copies a value (for example an account number) and marks the
 *   clip as sensitive on Android 13+ so it is hidden from the clipboard preview.
 *
 * Nothing else is exported; the app has no admin code (PDF §61).
 */
class MainActivity : FlutterActivity() {
    override fun configureFlutterEngine(flutterEngine: FlutterEngine) {
        super.configureFlutterEngine(flutterEngine)
        MethodChannel(flutterEngine.dartExecutor.binaryMessenger, CHANNEL).setMethodCallHandler { call, result ->
            when (call.method) {
                "setSecure" -> {
                    val enabled = call.argument<Boolean>("enabled") ?: false
                    if (enabled) {
                        window.addFlags(WindowManager.LayoutParams.FLAG_SECURE)
                    } else {
                        window.clearFlags(WindowManager.LayoutParams.FLAG_SECURE)
                    }
                    result.success(null)
                }
                "copySensitive" -> {
                    val text = call.argument<String>("text")
                    if (text == null) {
                        result.error("INVALID", "text is required", null)
                    } else {
                        copySensitive(text)
                        result.success(null)
                    }
                }
                else -> result.notImplemented()
            }
        }
    }

    private fun copySensitive(text: String) {
        val clipboard = getSystemService(Context.CLIPBOARD_SERVICE) as ClipboardManager
        val clip = ClipData.newPlainText("", text)
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
            clip.description.extras = PersistableBundle().apply {
                putBoolean(ClipDescription.EXTRA_IS_SENSITIVE, true)
            }
        }
        clipboard.setPrimaryClip(clip)
    }

    private companion object {
        const val CHANNEL = "com.strading.app/platform_security"
    }
}
