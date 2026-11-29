import java.util.Properties

plugins {
    id("com.android.application")
}

// Firma dell'APK: un file .properties FUORI dal repository (storeFile, storePassword, keyAlias, keyPassword),
// indicato dalla variabile d'ambiente OPENHOOP_FIRMA. Senza, si compila solo la versione di prova (debug).
val firma = Properties().apply {
    System.getenv("OPENHOOP_FIRMA")?.let { p -> file(p).takeIf { it.exists() }?.inputStream()?.use { load(it) } }
}

android {
    namespace = "io.github.lelus78.openhoop"
    compileSdk = 35

    defaultConfig {
        applicationId = "io.github.lelus78.openhoop"
        minSdk = 24
        targetSdk = 35
        versionCode = 2
        versionName = "1.0"
    }

    signingConfigs {
        if (!firma.isEmpty) {
            create("release") {
                storeFile = file(firma.getProperty("storeFile"))
                storePassword = firma.getProperty("storePassword")
                keyAlias = firma.getProperty("keyAlias")
                keyPassword = firma.getProperty("keyPassword")
            }
        }
    }

    buildTypes {
        release {
            isMinifyEnabled = false
            if (!firma.isEmpty) signingConfig = signingConfigs.getByName("release")
        }
    }

    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }
}

dependencies {
    implementation("com.journeyapps:zxing-android-embedded:4.3.0")   // lettore di QR code (Apache 2.0)
    implementation("androidx.activity:activity:1.9.3")
    implementation("androidx.core:core:1.13.1")
    // le librerie AndroidX portano kotlin-stdlib 1.8 e altre la -jdk7/-jdk8 1.6 (classi doppie): stessa versione per tutte
    implementation(platform("org.jetbrains.kotlin:kotlin-bom:1.8.22"))
}
