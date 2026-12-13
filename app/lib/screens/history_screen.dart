import 'package:flutter/material.dart';
import '../services/api_service.dart';

class HistoryScreen extends StatefulWidget {
  const HistoryScreen({super.key});

  @override
  State<HistoryScreen> createState() => _HistoryScreenState();
}

class _HistoryScreenState extends State<HistoryScreen> {
  List<dynamic> _pins = [];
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
      if (mounted) {
        setState(() => _pins = (d['recent_pins'] as List<dynamic>?) ?? []);
      }
    } catch (e) {
      if (mounted) {
        setState(() => _error = e.toString().replaceFirst('Exception: ', ''));
      }
    } finally {
      if (mounted) setState(() => _loading = false);
    }
  }

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      appBar: AppBar(title: const Text('Pin History')),
      body: _loading
          ? const Center(child: CircularProgressIndicator())
          : _error != null
              ? Center(child: Text(_error!))
              : _pins.isEmpty
                  ? const Center(
                      child: Text(
                        'No pins published yet.',
                        style: TextStyle(color: Color(0xFF8B90A8)),
                      ),
                    )
                  : RefreshIndicator(
                      onRefresh: _load,
                      child: ListView.builder(
                        padding: const EdgeInsets.all(16),
                        itemCount: _pins.length,
                        itemBuilder: (_, i) {
                          final p = _pins[i];
                          return Card(
                            color: const Color(0xFF1A1D27),
                            margin: const EdgeInsets.only(bottom: 10),
                            child: ListTile(
                              title: Text(
                                p['title'] ?? '',
                                maxLines: 2,
                                overflow: TextOverflow.ellipsis,
                              ),
                              subtitle: Text(
                                '${p['board_name'] ?? ''} · ${p['published_at'] ?? ''}',
                                style: const TextStyle(fontSize: 12, color: Color(0xFF8B90A8)),
                              ),
                              trailing: Text(
                                p['pin_type'] == 'ai' ? '✨ AI' : '🛒',
                                style: const TextStyle(fontSize: 14),
                              ),
                            ),
                          );
                        },
                      ),
                    ),
    );
  }
}
