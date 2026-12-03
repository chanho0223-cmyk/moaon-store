package com.moaon.store

import android.Manifest
import android.annotation.SuppressLint
import android.app.Activity
import android.content.Intent
import android.content.pm.PackageManager
import android.net.Uri
import android.os.Build
import android.os.Bundle
import android.provider.Settings
import android.view.View
import android.webkit.CookieManager
import android.webkit.JavascriptInterface
import android.webkit.ValueCallback
import android.webkit.WebChromeClient
import android.webkit.WebResourceRequest
import android.webkit.WebSettings
import android.webkit.WebView
import android.webkit.WebViewClient
import android.widget.Button
import android.widget.CheckBox
import android.widget.EditText
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.Spinner
import android.widget.ArrayAdapter
import android.widget.TextView
import android.widget.Toast
import androidx.activity.result.contract.ActivityResultContracts
import androidx.appcompat.app.AlertDialog
import androidx.appcompat.app.AppCompatActivity
import androidx.core.content.ContextCompat

class MainActivity : AppCompatActivity() {

    private lateinit var webView: WebView
    private lateinit var prefs: Prefs
    private lateinit var monitorButton: Button
    private var filePathCallback: ValueCallback<Array<Uri>>? = null
    private var pendingMonitorStart = false

    private val fileChooserLauncher = registerForActivityResult(
        ActivityResultContracts.StartActivityForResult()
    ) { result ->
        val data = result.data
        val uris: Array<Uri>? = when {
            result.resultCode == Activity.RESULT_OK && data?.clipData != null -> {
                val clip = data.clipData!!
                Array(clip.itemCount) { index -> clip.getItemAt(index).uri }
            }
            result.resultCode == Activity.RESULT_OK && data?.dataString != null ->
                arrayOf(Uri.parse(data.dataString))
            else -> null
        }
        filePathCallback?.onReceiveValue(uris)
        filePathCallback = null
    }

    private val permissionLauncher = registerForActivityResult(
        ActivityResultContracts.RequestMultiplePermissions()
    ) {
        if (pendingMonitorStart) {
            pendingMonitorStart = false
            startMonitorService()
        }
    }

    @SuppressLint("SetJavaScriptEnabled")
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        prefs = Prefs(this)
        setContentView(R.layout.activity_main)
        webView = findViewById(R.id.webview)
        monitorButton = findViewById(R.id.btn_monitor)
        Notifications.ensureChannels(this)

        webView.settings.apply {
            javaScriptEnabled = true
            domStorageEnabled = true
            databaseEnabled = true
            allowFileAccess = false
            allowContentAccess = true
            mixedContentMode = WebSettings.MIXED_CONTENT_COMPATIBILITY_MODE
            cacheMode = WebSettings.LOAD_DEFAULT
            userAgentString = "$userAgentString MoaonApp/1.0"
        }
        CookieManager.getInstance().apply {
            setAcceptCookie(true)
            setAcceptThirdPartyCookies(webView, true)
        }
        webView.addJavascriptInterface(Bridge(), "MoaonAndroid")
        webView.webViewClient = object : WebViewClient() {
            override fun shouldOverrideUrlLoading(view: WebView?, request: WebResourceRequest?): Boolean {
                return request?.url?.let { handleUri(it) } ?: false
            }

            @Deprecated("Deprecated in Java")
            override fun shouldOverrideUrlLoading(view: WebView?, url: String?): Boolean {
                return url?.let { handleUri(Uri.parse(it)) } ?: false
            }
        }
        webView.webChromeClient = object : WebChromeClient() {
            override fun onShowFileChooser(
                webView: WebView?,
                callback: ValueCallback<Array<Uri>>?,
                params: WebChromeClient.FileChooserParams?
            ): Boolean {
                filePathCallback?.onReceiveValue(null)
                filePathCallback = callback
                return try {
                    val intent = params?.createIntent() ?: Intent(Intent.ACTION_GET_CONTENT).apply {
                        type = "*/*"
                    }
                    fileChooserLauncher.launch(intent)
                    true
                } catch (e: Exception) {
                    filePathCallback = null
                    false
                }
            }
        }

        findViewById<Button>(R.id.btn_settings).setOnClickListener { showSetup() }
        findViewById<Button>(R.id.btn_reload).setOnClickListener { webView.reload() }
        monitorButton.setOnClickListener {
            if (prefs.monitoring) stopMonitor() else requestStartMonitor()
        }

        requestBasePermissions()
        updateMonitorButton()
        if (prefs.serverUrl.isNotBlank()) {
            loadApp()
        } else {
            showSetup()
        }
        if (prefs.monitoring && hasPhonePermission()) {
            startMonitorService()
        }
    }

    private fun loadApp() {
        if (prefs.serverUrl.isBlank()) {
            showSetup()
            return
        }
        webView.loadUrl("${prefs.serverUrl}/app")
    }

    private fun handleUri(uri: Uri): Boolean {
        return when (uri.scheme?.lowercase()) {
            "sms", "smsto" -> {
                val phone = uri.schemeSpecificPart.substringBefore("?").trim()
                val body = uri.getQueryParameter("body").orEmpty()
                SmsSender.openComposer(this, phone, body, prefs.simSubId)
                true
            }
            "tel" -> {
                startActivity(Intent(Intent.ACTION_DIAL, uri))
                true
            }
            "mailto" -> {
                startActivity(Intent(Intent.ACTION_SENDTO, uri))
                true
            }
            "http", "https" -> {
                val serverHost = try { Uri.parse(prefs.serverUrl).host.orEmpty() } catch (_: Exception) { "" }
                val host = uri.host.orEmpty()
                if (host.isNotEmpty() && serverHost.isNotEmpty() && host != serverHost) {
                    startActivity(Intent(Intent.ACTION_VIEW, uri))
                    true
                } else {
                    false
                }
            }
            else -> false
        }
    }

    private fun requestBasePermissions() {
        val needed = mutableListOf(
            Manifest.permission.READ_PHONE_STATE,
            Manifest.permission.READ_PHONE_NUMBERS,
            Manifest.permission.READ_CALL_LOG
        )
        if (Build.VERSION.SDK_INT >= 33) needed.add(Manifest.permission.POST_NOTIFICATIONS)
        val missing = needed.filter {
            ContextCompat.checkSelfPermission(this, it) != PackageManager.PERMISSION_GRANTED
        }
        if (missing.isNotEmpty()) permissionLauncher.launch(missing.toTypedArray())
    }

    private fun hasPhonePermission(): Boolean =
        ContextCompat.checkSelfPermission(this, Manifest.permission.READ_PHONE_STATE) ==
                PackageManager.PERMISSION_GRANTED

    private fun requestStartMonitor() {
        if (prefs.deviceToken.isBlank()) {
            Toast.makeText(this, R.string.token_missing, Toast.LENGTH_LONG).show()
            showSetup()
            return
        }
        if (!hasPhonePermission()) {
            pendingMonitorStart = true
            permissionLauncher.launch(arrayOf(Manifest.permission.READ_PHONE_STATE))
            Toast.makeText(this, R.string.permission_needed, Toast.LENGTH_LONG).show()
            return
        }
        startMonitorService()
    }

    private fun startMonitorService() {
        if (!hasPhonePermission()) return
        prefs.monitoring = true
        val intent = Intent(this, CallMonitorService::class.java)
        try {
            ContextCompat.startForegroundService(this, intent)
            updateMonitorButton()
            Toast.makeText(this, R.string.monitor_on, Toast.LENGTH_LONG).show()
        } catch (e: Exception) {
            prefs.monitoring = false
            updateMonitorButton()
            Toast.makeText(this, "통화 감지를 시작하지 못했습니다: ${e.message}", Toast.LENGTH_LONG).show()
        }
    }

    private fun stopMonitor() {
        prefs.monitoring = false
        stopService(Intent(this, CallMonitorService::class.java))
        updateMonitorButton()
        Toast.makeText(this, R.string.monitor_off, Toast.LENGTH_SHORT).show()
    }

    private fun updateMonitorButton() {
        monitorButton.text = getString(if (prefs.monitoring) R.string.monitor_stop else R.string.monitor_start)
    }

    private fun showSetup() {
        val padding = (16 * resources.displayMetrics.density).toInt()
        val container = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(padding, padding / 2, padding, 0)
        }
        container.addView(TextView(this).apply {
            text = getString(R.string.setup_help)
            textSize = 14f
        })
        val urlField = EditText(this).apply {
            hint = getString(R.string.server_url)
            setText(prefs.serverUrl)
            textSize = 18f
        }
        val tokenField = EditText(this).apply {
            hint = getString(R.string.device_token)
            setText(prefs.deviceToken)
            textSize = 16f
        }
        container.addView(TextView(this).apply { text = getString(R.string.server_url); textSize = 16f })
        container.addView(urlField)
        container.addView(TextView(this).apply { text = getString(R.string.device_token); textSize = 16f })
        container.addView(tokenField)

        val sims = Sims.list(this)
        val simLabels = mutableListOf("기본 SIM (OS 선택)")
        simLabels.addAll(sims.map { "${it.label} · ${it.carrier} (SIM ${it.slot + 1})" })
        val simSpinner = Spinner(this).apply {
            adapter = ArrayAdapter(this@MainActivity, android.R.layout.simple_spinner_dropdown_item, simLabels)
            val index = sims.indexOfFirst { it.subId == prefs.simSubId }
            setSelection(if (index >= 0) index + 1 else 0)
        }
        container.addView(TextView(this).apply { text = getString(R.string.sim_select); textSize = 16f })
        container.addView(simSpinner)

        val direct = CheckBox(this).apply {
            text = getString(R.string.direct_sms)
            isChecked = prefs.allowDirectSms
            textSize = 16f
        }
        val directWarning = TextView(this).apply {
            text = getString(R.string.direct_sms_warning)
            textSize = 13f
            setTextColor(0xFFB45309.toInt())
        }
        container.addView(direct)
        container.addView(directWarning)

        val scroll = ScrollView(this).apply { addView(container) }
        AlertDialog.Builder(this)
            .setTitle(R.string.setup_title)
            .setView(scroll)
            .setPositiveButton(R.string.save) { _, _ ->
                prefs.serverUrl = urlField.text.toString()
                prefs.deviceToken = tokenField.text.toString()
                val selected = simSpinner.selectedItemPosition
                prefs.simSubId = if (selected <= 0) -1 else sims[selected - 1].subId
                prefs.allowDirectSms = direct.isChecked
                if (direct.isChecked &&
                    ContextCompat.checkSelfPermission(this, Manifest.permission.SEND_SMS) !=
                    PackageManager.PERMISSION_GRANTED
                ) {
                    permissionLauncher.launch(arrayOf(Manifest.permission.SEND_SMS))
                }
                loadApp()
                if (prefs.monitoring) startMonitorService()
            }
            .setNegativeButton(R.string.later) { _, _ ->
                if (prefs.serverUrl.isNotBlank()) loadApp()
            }
            .show()
    }

    inner class Bridge {
        @JavascriptInterface
        fun getDeviceToken(): String = prefs.deviceToken

        @JavascriptInterface
        fun getServerUrl(): String = prefs.serverUrl

        @JavascriptInterface
        fun getSims(): String = Sims.json(this@MainActivity)

        @JavascriptInterface
        fun getSimSubId(): Int = prefs.simSubId

        @JavascriptInterface
        fun openSmsComposer(phone: String, body: String, subId: Int): Boolean {
            runOnUiThread {
                SmsSender.openComposer(this@MainActivity, phone, body, if (subId >= 0) subId else prefs.simSubId)
            }
            return true
        }

        @JavascriptInterface
        fun sendSmsDirect(phone: String, body: String, subId: Int): Boolean {
            if (!prefs.allowDirectSms) return false
            return SmsSender.sendDirect(this@MainActivity, phone, body, if (subId >= 0) subId else prefs.simSubId)
        }

        @JavascriptInterface
        fun startMonitoring(): Boolean {
            runOnUiThread { requestStartMonitor() }
            return true
        }

        @JavascriptInterface
        fun stopMonitoring(): Boolean {
            runOnUiThread { stopMonitor() }
            return true
        }

        @JavascriptInterface
        fun isMonitoring(): Boolean = prefs.monitoring

        @JavascriptInterface
        fun openBatterySettings(): Boolean {
            runOnUiThread {
                try {
                    startActivity(Intent(Settings.ACTION_IGNORE_BATTERY_OPTIMIZATION_SETTINGS))
                } catch (_: Exception) {
                }
            }
            return true
        }
    }

    override fun onResume() {
        super.onResume()
        updateMonitorButton()
    }

    override fun onPause() {
        CookieManager.getInstance().flush()
        super.onPause()
    }

    @Deprecated("Deprecated in Java")
    override fun onBackPressed() {
        if (webView.canGoBack()) webView.goBack() else super.onBackPressed()
    }
}
