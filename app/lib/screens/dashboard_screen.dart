import 'package:flutter/material.dart';
import '../services/api_service.dart';
import 'login_screen.dart';
import 'create_pin_screen.dart';
import 'history_screen.dart';
import 'settings_screen.dart';

class DashboardScreen extends StatefulWidget {
  const DashboardScreen({super.key});

  @override
  State<DashboardScreen> createState() => _DashboardScreenState();
}

class _DashboardScreenState extends State<DashboardScreen> {
  Map<String, dynamic>? _data;
  bool _loading = true;
  String? _error;

  @override
  void initState() {
    super.initState();
    _load();
  }

  Future<void> _load() async {
    setState(() {
      _loading = true;
      _error = null;
    });
    try {
      final d = await ApiService.getDashboard();
      if (mounted) setState(() => _data = d);
    } catch (e) {
      if (mounted) {
        setState(() => _error = e.toString().replaceFirst('Exception: ', ''));
      }
    } finally {
      if (mounted) setState(() => _loading = false);
    }
  }

  Future<void> _logout() async {
    await ApiService.logout();
    if (!mounted) return;
    Navigator.of(context).pushAndRemoveUntil(
      MaterialPageRoute(builder: (_) => const LoginScreen()),
      (_) => false,
    );
  }

  @override
  Widget build(BuildContext context) {
    final status = (_data?['status'] as Map<String, dynamic>?) ?? {};
    final recent = (_data?['recent_pins'] as List<dynamic>?) ?? [];
    final username = _data?['user']?['username'] ?? '';

    return Scaffold(
      appBar: AppBar(
        title: Text(username.isNotEmpty ? 'PinOrbit · $username' : 'PinOrbit'),
        actions: [
          IconButton(
            icon: const Icon(Icons.history),
            tooltip: 'Pin History',
            onPressed: () {
              Navigator.of(context).push(
                MaterialPageRoute(builder: (_) => const HistoryScreen()),
              );
            },
          ),
          IconButton(
            icon: const Icon(Icons.settings),
            tooltip: 'Settings',
            onPressed: () async {
              final updated = await Navigator.of(context).push<bool>(
                MaterialPageRoute(builder: (_) => const SettingsScreen()),
              );
              if (updated == true) _load();
            },
          ),
          IconButton(icon: const Icon(Icons.refresh), onPressed: _load),
          IconButton(icon: const Icon(Icons.logout), onPressed: _logout),
        ],
      ),
      floatingActionButton: FloatingActionButton.extended(
        backgroundColor: const Color(0xFFE60023),
        onPressed: () async {
          final created = await Navigator.of(context).push<bool>(
            MaterialPageRoute(builder: (_) => const CreatePinScreen()),
          );
          if (created == true) _load();
        },
        icon: const Icon(Icons.add),
        label: const Text('Create Pin'),
      ),
      body: _loading
          ? const Center(child: CircularProgressIndicator())
          : _error != null
              ? Center(
                  child: Padding(
                    padding: const EdgeInsets.all(24),
                    child: Column(
                      mainAxisSize: MainAxisSize.min,
                      children: [
                        Text(_error!, textAlign: TextAlign.center),
                        const SizedBox(height: 16),
                        FilledButton(onPressed: _load, child: const Text('Retry')),
                      ],
                    ),
                  ),
                )
              : RefreshIndicator(
                  onRefresh: _load,
                  child: ListView(
                    padding: const EdgeInsets.all(16),
                    children: [
                      Wrap(
                        spacing: 8,
                        runSpacing: 8,
                        children: [
                          _statusChip('Gemini', status['gemini'] == true),
                          _statusChip('Pinterest', status['pinterest'] == true),
                          _statusChip('HuggingFace', status['hf'] == true),
                        ],
                      ),
                      const SizedBox(height: 16),
                      Row(
                        children: [
                          Expanded(
                            child: _statCard(
                              'Total Pins',
                              '${_data?['total_pins'] ?? 0}',
                              Icons.push_pin_outlined,
                            ),
                          ),
                          const SizedBox(width: 12),
                          Expanded(
                            child: _statCard(
                              'Boards Used',
                              '${_data?['boards_count'] ?? 0}',
                              Icons.dashboard_outlined,
                            ),
                          ),
                        ],
                      ),
                      const SizedBox(height: 24),
                      const Text(
                        'Recent Pins',
                        style: TextStyle(fontSize: 16, fontWeight: FontWeight.w700),
                      ),
                      const SizedBox(height: 10),
                      if (recent.isEmpty)
                        Container(
                          padding: const EdgeInsets.all(24),
                          decoration: BoxDecoration(
                            color: const Color(0xFF1A1D27),
                            borderRadius: BorderRadius.circular(12),
                          ),
                          child: const Text(
                            'No pins yet. Create Pin flow coming in Phase 2!',
                            textAlign: TextAlign.center,
                            style: TextStyle(color: Color(0xFF8B90A8)),
                          ),
                        )
                      else
                        ...recent.map((pin) => Card(
                              color: const Color(0xFF1A1D27),
                              margin: const EdgeInsets.only(bottom: 10),
                              child: ListTile(
                                title: Text(
                                  pin['title'] ?? '',
                                  maxLines: 1,
                                  overflow: TextOverflow.ellipsis,
                                ),
                                subtitle: Text(
                                  '${pin['board_name'] ?? ''} · ${pin['published_at'] ?? ''}',
                                  style: const TextStyle(fontSize: 12, color: Color(0xFF8B90A8)),
                                ),
                                trailing: Text(
                                  pin['pin_type'] == 'ai' ? '✨ AI' : '🛒',
                                  style: const TextStyle(fontSize: 14),
                                ),
                              ),
                            )),
                    ],
                  ),
                ),
    );
  }

  Widget _statusChip(String label, bool ok) {
    return Chip(
      avatar: Icon(
        ok ? Icons.check_circle : Icons.cancel,
        size: 16,
        color: ok ? const Color(0xFF22C55E) : const Color(0xFFE60023),
      ),
      label: Text(label, style: const TextStyle(fontSize: 12)),
      backgroundColor: const Color(0xFF1A1D27),
      side: const BorderSide(color: Color(0xFF2E3348)),
    );
  }

  Widget _statCard(String label, String value, IconData icon) {
    return Container(
      padding: const EdgeInsets.all(16),
      decoration: BoxDecoration(
        color: const Color(0xFF1A1D27),
        borderRadius: BorderRadius.circular(12),
        border: Border.all(color: const Color(0xFF2E3348)),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Icon(icon, color: const Color(0xFFE60023), size: 20),
          const SizedBox(height: 10),
          Text(value, style: const TextStyle(fontSize: 24, fontWeight: FontWeight.w800)),
          const SizedBox(height: 2),
          Text(label, style: const TextStyle(fontSize: 12, color: Color(0xFF8B90A8))),
        ],
      ),
    );
  }
}
