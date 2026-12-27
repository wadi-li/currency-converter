plugins {
    id("com.android.application")
    id("com.chaquo.python")
}

// Общий код с настольной версией (../../app.py, sources.py, index.html) копируется при сборке.
val shared = rootProject.file("..")
val genPy = layout.buildDirectory.dir("generated/sharedPython").get().asFile
val genAssets = layout.buildDirectory.dir("generated/sharedAssets").get().asFile
copy { from(shared) { include("app.py", "sources.py") }; into(genPy) }
copy { from(shared) { include("index.html") }; into(genAssets) }

android {
    namespace = "io.github.wadili.currency"
    compileSdk = 35

    defaultConfig {
        applicationId = "io.github.wadili.currency"
        minSdk = 24
        targetSdk = 35
        versionCode = 3
        versionName = shared.resolve("app.py").readLines().first { it.startsWith("VERSION = ") }.substringAfter(34.toChar()).substringBefore(34.toChar())
        ndk { abiFilters += listOf("arm64-v8a", "x86_64") }
    }

    signingConfigs {
        create("release") {
            val ks = System.getenv("KEYSTORE_PATH")
            if (ks != null && file(ks).exists()) {
                storeFile = file(ks)
                storePassword = System.getenv("KEYSTORE_PASSWORD")
                keyAlias = System.getenv("KEY_ALIAS")
                keyPassword = System.getenv("KEY_PASSWORD")
            } else {
                val dbg = signingConfigs.getByName("debug")
                storeFile = dbg.storeFile; storePassword = dbg.storePassword
                keyAlias = dbg.keyAlias; keyPassword = dbg.keyPassword
            }
        }
    }

    buildTypes {
        release {
            isMinifyEnabled = false
            signingConfig = signingConfigs.getByName("release")
        }
    }

    sourceSets.getByName("main").assets.srcDir(genAssets)

    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }
}

chaquopy {
    defaultConfig {
        version = "3.14"
    }
    sourceSets {
        getByName("main") { srcDir(genPy) }
    }
}
