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
    compileSdk = flutter.compileSdkVersion
    ndkVersion = flutter.ndkVersion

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

    buildTypes {
        release {
            // Deliberately no signing config. The consumer app is APK-only with no
            // Google Play App Signing (D-089); how release builds are signed and how
            // the key is held is an open decision (Q-064). Until then a release build
            // is unsigned and cannot be installed, and it is never signed with the
            // debug key.
        }
    }
}

flutter {
    source = "../.."
}
