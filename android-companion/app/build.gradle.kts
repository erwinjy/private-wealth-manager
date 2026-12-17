plugins { id("com.android.application"); id("org.jetbrains.kotlin.android") }
android { namespace="cn.local.privatewealth.companion"; compileSdk=35
    defaultConfig {
        applicationId="cn.local.privatewealth.companion"; minSdk=26; targetSdk=35
        versionCode=3; versionName="1.0-rc3"
        testInstrumentationRunner="androidx.test.runner.AndroidJUnitRunner"
    }
    compileOptions {
        sourceCompatibility=JavaVersion.VERSION_17
        targetCompatibility=JavaVersion.VERSION_17
    }
}
kotlin { jvmToolchain(17) }
dependencies {
    implementation("androidx.core:core-ktx:1.15.0")
    implementation("androidx.work:work-runtime-ktx:2.10.0")
    implementation("androidx.security:security-crypto:1.1.0-alpha06")
    androidTestImplementation("androidx.test:runner:1.6.2")
    androidTestImplementation("androidx.test.ext:junit:1.2.1")
}
