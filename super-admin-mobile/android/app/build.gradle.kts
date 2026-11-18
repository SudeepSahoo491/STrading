import java.util.Properties

plugins {
    id("com.android.application")
    id("kotlin-android")
    // The Flutter Gradle Plugin must be applied after the Android and Kotlin Gradle plugins.
    id("dev.flutter.flutter-gradle-plugin")
}

android {
    // The Super Admin app (D-083 item 4, D-105): its own application ID, never the consumer app's.
    namespace = "com.strading.superadmin"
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
        applicationId = "com.strading.superadmin"
        // Android 9: StrongBox and the biometric APIs this app relies on.
        minSdk = 28
        targetSdk = flutter.targetSdkVersion
        versionCode = flutter.versionCode
        versionName = flutter.versionName
    }

    // Release signing (D-105, D-127 item 8): the owner's own keystore, outside the repository.
    // STRADING_SIGNING_PROPERTIES names a properties file with storeFile and keyAlias; the
    // password comes only from STRADING_SIGNING_PASSWORD in the build shell. Without them a
    // release build stays unsigned (never the debug key).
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

dependencies {
    implementation("androidx.biometric:biometric:1.1.0")
    implementation("androidx.fragment:fragment-ktx:1.8.5")
    testImplementation("junit:junit:4.13.2")
}
