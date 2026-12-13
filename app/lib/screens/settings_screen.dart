import 'package:flutter/material.dart';
import '../services/api_service.dart';

class SettingsScreen extends StatefulWidget {
  const SettingsScreen({super.key});

  @override
  State<SettingsScreen> createState() => _SettingsScreenState();
}

class _SettingsScreenState extends State<SettingsScreen> {
  final _geminiKeyCtrl = TextEditingController();
  final _hfKeyCtrl = TextEditingController();
  final _pinAppIdCtrl = TextEditingController();
  final _pinSecretCtrl = TextEditingController();
  final _pinTokenCtrl = TextEditingController();
  final _scraperKeyCtrl = TextEditingController();

  String _geminiModel = 'gemini-2.5-flash';
  String _region = 'IN';
  bool _loading = true;
  bool _saving = false;

  @override
  void initState() {
    super.initState();
    _load();
  }

  Future<void> _load() async {
    try {
      final d = await ApiService.getSettings();
      if (!mounted) return;
      _geminiKeyCtrl.text = d['gemini_api_key'] ?? '';
      _hfKeyCtrl.text = d['hf_api_key'] ?? '';
      _pinAppIdCtrl.text = d['pinterest_app_id'] ?? '';
      _pinSecretCtrl.text = d['pinterest_app_secret'] ?? '';
      _pinTokenCtrl.text = d['pinterest_access_token'] ?? '';
      _scraperKeyCtrl.text = d['scraper_api_key'] ?? '';
      setState(() {
        _geminiModel = (d['gemini_model'] as String?)?.isNotEmpty == true
            ? d['gemini_model']
            : 'gemini-2.5-flash';
        _region = (d['amazon_region'] as String?)?.isNotEmpty == true
            ? d['amazon_region']
            : 'IN';
        _loading = false;
      });
    } catch (e) {
      if (mounted) {
        setState(() => _loading = false);
        ScaffoldMessenger.of(context).showSnackBar(
          SnackBar(content: Text(e.toString().replaceFirst('Exception: ', ''))),
        );
      }
    }
  }

  Future<void> _save() async {
    setState(() => _saving = true);
    try {
      await ApiService.saveSettings({
        'gemini_api_key': _geminiKeyCtrl.text.trim(),
        'gemini_model': _geminiModel,
        'hf_api_key': _hfKeyCtrl.text.trim(),
        'pinterest_app_id': _pinAppIdCtrl.text.trim(),
        'pinterest_app_secret': _pinSecretCtrl.text.trim(),
        'pinterest_access_token': _pinTokenCtrl.text.trim(),
        'scraper_api_key': _scraperKeyCtrl.text.trim(),
        'amazon_region': _region,
      });
      if (!mounted) return;
      ScaffoldMessenger.of(context).showSnackBar(
        const SnackBar(content: Text('✅ Settings saved!')),
      );
      Navigator.of(context).pop(true);
    } catch (e) {
      if (mounted) {
        ScaffoldMessenger.of(context).showSnackBar(
          SnackBar(content: Text(e.toString().replaceFirst('Exception: ', ''))),
        );
      }
    } finally {
      if (mounted) setState(() => _saving = false);
    }
  }

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      appBar: AppBar(title: const Text('API Keys & Settings')),
      body: _loading
          ? const Center(child: CircularProgressIndicator())
          : ListView(
              padding: const EdgeInsets.all(16),
              children: [
                TextField(
                  controller: _geminiKeyCtrl,
                  obscureText: true,
                  decoration: const InputDecoration(labelText: 'Gemini API Key'),
                ),
                const SizedBox(height: 12),
                DropdownButtonFormField<String>(
                  initialValue: _geminiModel,
                  decoration: const InputDecoration(labelText: 'Gemini Model'),
                  items: const [
                    DropdownMenuItem(value: 'gemini-2.5-flash', child: Text('gemini-2.5-flash')),
                    DropdownMenuItem(value: 'gemini-2.0-flash', child: Text('gemini-2.0-flash')),
                    DropdownMenuItem(value: 'gemini-1.5-flash', child: Text('gemini-1.5-flash')),
                    DropdownMenuItem(value: 'gemini-1.5-pro', child: Text('gemini-1.5-pro')),
                  ],
                  onChanged: (v) => setState(() => _geminiModel = v ?? 'gemini-2.5-flash'),
                ),
                const SizedBox(height: 16),
                TextField(
                  controller: _hfKeyCtrl,
                  obscureText: true,
                  decoration: const InputDecoration(labelText: 'Hugging Face Token (optional)'),
                ),
                const SizedBox(height: 16),
                TextField(
                  controller: _pinAppIdCtrl,
                  decoration: const InputDecoration(labelText: 'Pinterest App ID'),
                ),
                const SizedBox(height: 12),
                TextField(
                  controller: _pinSecretCtrl,
                  obscureText: true,
                  decoration: const InputDecoration(labelText: 'Pinterest App Secret'),
                ),
                const SizedBox(height: 12),
                TextField(
                  controller: _pinTokenCtrl,
                  obscureText: true,
                  decoration: const InputDecoration(labelText: 'Pinterest Access Token'),
                ),
                const SizedBox(height: 16),
                TextField(
                  controller: _scraperKeyCtrl,
                  obscureText: true,
                  decoration: const InputDecoration(labelText: 'Scraper API Key (optional)'),
                ),
                const SizedBox(height: 12),
                DropdownButtonFormField<String>(
                  initialValue: _region,
                  decoration: const InputDecoration(labelText: 'Amazon Region'),
                  items: const [
                    DropdownMenuItem(value: 'IN', child: Text('IN — Amazon India')),
                    DropdownMenuItem(value: 'US', child: Text('US — Amazon USA')),
                    DropdownMenuItem(value: 'UK', child: Text('UK — Amazon UK')),
                  ],
                  onChanged: (v) => setState(() => _region = v ?? 'IN'),
                ),
                const SizedBox(height: 24),
                FilledButton(
                  onPressed: _saving ? null : _save,
                  style: FilledButton.styleFrom(
                    backgroundColor: const Color(0xFFE60023),
                    padding: const EdgeInsets.symmetric(vertical: 14),
                  ),
                  child: _saving
                      ? const SizedBox(
                          height: 20,
                          width: 20,
                          child: CircularProgressIndicator(strokeWidth: 2, color: Colors.white),
                        )
                      : const Text('Save Settings', style: TextStyle(fontWeight: FontWeight.w700)),
                ),
              ],
            ),
    );
  }
}
