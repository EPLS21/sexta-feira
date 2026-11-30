import java.util.Properties

plugins {
    id("com.android.application")
    id("org.jetbrains.kotlin.android")
}

// Assinatura de release: android/keystore.properties (fica fora do Git). Sem ele, o release sai sem assinatura.
val keystoreProps = Properties().apply {
    val f = rootProject.file("keystore.properties")
    if (f.exists()) f.inputStream().use { load(it) }
}

android {
    namespace = "io.github.epls21.sextafeira"
    compileSdk = 35

    defaultConfig {
        applicationId = "io.github.epls21.sextafeira"
        minSdk = 26
        targetSdk = 35
        versionCode = 3
        versionName = "2.1.0"
        // POCO F7 e S20 FE são ARM 64 bits; 32 bits fica para celulares antigos. Deixa o APK bem menor.
        ndk { abiFilters += listOf("arm64-v8a", "armeabi-v7a") }
    }

    signingConfigs {
        if (keystoreProps.getProperty("storeFile") != null) {
            create("release") {
                storeFile = rootProject.file(keystoreProps.getProperty("storeFile"))
                storePassword = keystoreProps.getProperty("storePassword")
                keyAlias = keystoreProps.getProperty("keyAlias")
                keyPassword = keystoreProps.getProperty("keyPassword")
            }
        }
    }

    buildTypes {
        release {
            isMinifyEnabled = false
            signingConfig = signingConfigs.findByName("release")
        }
    }
    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }
    kotlinOptions { jvmTarget = "17" }
}

dependencies {
    // Leitor de QR do Google Play Services: abre a câmera do próprio sistema, sem pedir permissão de câmera ao app.
    implementation("com.google.android.gms:play-services-code-scanner:16.1.0")
    // Reconhecimento de voz offline (palavra "Sexta-Feira" em segundo plano). O modelo é baixado no 1º uso.
    implementation("com.alphacephei:vosk-android:0.3.47@aar")
    implementation("net.java.dev.jna:jna:5.13.0@aar")

    testImplementation("junit:junit:4.13.2")
}
