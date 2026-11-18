import java.security.MessageDigest
import java.util.Properties

plugins {
    id("com.android.application")
    id("kotlin-android")
    // The Flutter Gradle Plugin must be applied after the Android and Kotlin Gradle plugins.
    id("dev.flutter.flutter-gradle-plugin")
}

android {
    // Application ID chosen by the owner (2026-10-05). It is permanent once an APK
    // is distributed and is tied to release signing and verified App Links.
    namespace = "com.strading.app"
    // Plugins ask for SDK 36 and NDK 27 (Phase 13 build warnings); the target stays 35.
    compileSdk = 36
    ndkVersion = "27.0.12077973"

    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_11
        targetCompatibility = JavaVersion.VERSION_11
    }

    kotlinOptions {
        jvmTarget = JavaVersion.VERSION_11.toString()
    }

    defaultConfig {
        applicationId = "com.strading.app"
        // API 24 minimum (owner, D-088 / C-6).
        minSdk = 24
        // The release target-SDK policy is set with the release decision (Q-064);
        // until then the Flutter toolchain default applies.
        targetSdk = flutter.targetSdkVersion
        versionCode = flutter.versionCode
        versionName = flutter.versionName
    }

    // Release signing (D-127 item 8): the owner's own keystore, outside the repository. The
    // properties file named by STRADING_SIGNING_PROPERTIES gives storeFile and keyAlias; the
    // password comes only from STRADING_SIGNING_PASSWORD in the build shell. Without them a
    // release build stays unsigned (it never falls back to the debug key).
    val signingProperties = System.getenv("STRADING_SIGNING_PROPERTIES")
    val repositoryRoot = rootProject.rootDir.parentFile.parentFile.canonicalPath
    signingConfigs {
        if (signingProperties != null) {
            create("release") {
                val source = file(signingProperties)
                require(!source.canonicalPath.startsWith(repositoryRoot)) {
                    "The signing properties must live outside the repository."
                }
                val values = Properties().apply { source.inputStream().use { load(it) } }
                val keystore = file(values.getProperty("storeFile"))
                require(!keystore.canonicalPath.startsWith(repositoryRoot)) {
                    "The keystore must live outside the repository."
                }
                storeFile = keystore
                storeType = "pkcs12"
                keyAlias = values.getProperty("keyAlias")
                val password = System.getenv("STRADING_SIGNING_PASSWORD")
                    ?: error("STRADING_SIGNING_PASSWORD is not set in this shell.")
                storePassword = password
                keyPassword = password
            }
        }
    }

    buildTypes {
        release {
            signingConfig = signingConfigs.findByName("release")
        }
    }
}

flutter {
    source = "../.."
}

// D-099: pdfrx 2.1.5 downloads the prebuilt PDFium (bblanchon/pdfium-binaries, chromium/7202)
// at CMake time without a checksum. The archives were verified against the publisher's
// pdfium-sha256sum.txt for that release; every libpdfium.so that reaches the APK must match
// the library inside those archives, or the build fails.
val pdfiumLibrarySha256 = mapOf(
    "armeabi-v7a" to "85545e63b9e370151d8a1afc59d7c3b6ea46613ddfd063c386b40568018fc6cf",
    "arm64-v8a" to "dfeefb198af9de231bace1ad23d5c17b8c4c75151b968277213bcefea957caf1",
    "x86" to "905f8f88006fd67e45fb427490097991153247e5cc9bd5c3b4ec7dc219e067a3",
    "x86_64" to "eb54f96d9e519e05823420892399c7b0500d1c4465d4408884c1ee478792b133",
)

fun sha256Of(file: File): String =
    MessageDigest.getInstance("SHA-256").digest(file.readBytes()).joinToString("") { "%02x".format(it) }

fun verifyPdfium(root: File) {
    root.walkTopDown().filter { it.isFile && it.name == "libpdfium.so" }.forEach { lib ->
        val abi = lib.parentFile.name
        val expected = pdfiumLibrarySha256[abi] ?: throw GradleException("Unexpected PDFium ABI: $lib")
        if (sha256Of(lib) != expected) throw GradleException("PDFium checksum mismatch: $lib")
    }
}

// Checked after merging and again after symbol stripping, which produces the libraries the APK packages.
tasks.matching {
    (it.name.startsWith("merge") && it.name.endsWith("NativeLibs")) ||
        (it.name.startsWith("strip") && it.name.endsWith("DebugSymbols"))
}.configureEach {
    val merged = outputs.files
    doLast {
        var checked = 0
        merged.forEach { dir ->
            if (dir.exists()) {
                verifyPdfium(dir)
                checked += dir.walkTopDown().count { it.isFile && it.name == "libpdfium.so" }
            }
        }
        if (checked == 0) throw GradleException("No PDFium library found to verify in $name")
        logger.lifecycle("PDFium SHA-256 verified: $checked libpdfium.so file(s) in $name")
    }
}

dependencies {
    // D-099: the native player for delivered video and audio, fed only by the protected
    // store's encrypted data source (no network data source, casting or media session).
    implementation("androidx.media3:media3-exoplayer:1.8.0")
    // D-139: Play Integrity standard requests (Cloud-Console path, default verdicts only).
    implementation("com.google.android.play:integrity:1.6.0")
    testImplementation("junit:junit:4.13.2")
}
