import 'dart:convert';
import 'package:flutter/material.dart';
import '../services/api_service.dart';

class CreatePinScreen extends StatefulWidget {
  const CreatePinScreen({super.key});

  @override
  State<CreatePinScreen> createState() => _CreatePinScreenState();
}

class _CreatePinScreenState extends State<CreatePinScreen> {
  final _topicCtrl = TextEditingController();
  final _descCtrl = TextEditingController();
  final _linkCtrl = TextEditingController();

  bool _withLink = true;
  bool _loading = false;
  String? _error;

  List<String> _boards = [];
  String? _selectedBoard;
  Map<String, dynamic>? _generated;

  @override
  void initState() {
    super.initState();
    _loadBoards();
  }

  Future<void> _loadBoards() async {
    try {
      final b = await ApiService.getBoards();
      if (mounted) setState(() => _boards = b);
    } catch (_) {}
  }

  Future<void> _generate() async {
    final topic = _topicCtrl.text.trim();
    if (topic.isEmpty) {
      setState(() => _error = 'Please enter a topic');
      return;
    }
    if (!_withLink && _descCtrl.text.trim().isEmpty) {
      setState(() => _error = 'Please describe what this $topic should have');
      return;
    }

    setState(() {
      _loading = true;
      _error = null;
      _generated = null;
    });

    try {
      final res = _withLink
          ? await ApiService.searchProduct(topic)
          : await ApiService.generateAiPin(topic, _descCtrl.text.trim());
      if (!mounted) return;
      final suggested = res['suggested_board'] as String?;
      setState(() {
        _generated = res;
        if (suggested != null && _boards.contains(suggested)) {
          _selectedBoard = suggested;
        } else if (_boards.isNotEmpty) {
          _selectedBoard = _boards.first;
        } else {
          _selectedBoard = suggested;
        }
      });
    } catch (e) {
      if (mounted) {
        setState(() => _error = e.toString().replaceFirst('Exception: ', ''));
      }
    } finally {
      if (mounted) setState(() => _loading = false);
    }
  }

  Future<void> _publish() async {
    if (_generated == null || _selectedBoard == null) return;
    if (_withLink && _linkCtrl.text.trim().isEmpty) {
      setState(() => _error = 'Please paste your affiliate link');
      return;
    }

    setState(() {
      _loading = true;
      _error = null;
    });

    try {
      final res = await ApiService.publishPin(
        title: _generated!['pin_title'] ?? _generated!['title'] ?? '',
        description: _generated!['pin_description'] ?? '',
        altText: _generated!['pin_alt_text'] ?? '',
        boardName: _selectedBoard!,
        link: _withLink ? _linkCtrl.text.trim() : 'https://pinterest.com',
        imageUrl: _generated!['image_url'] ?? '',
        imageB64: _generated!['image_b64'] ?? '',
        asin: _generated!['asin'] ?? '',
        topic: _topicCtrl.text.trim(),
        pinType: _withLink ? 'amazon' : 'ai',
      );
      if (!mounted) return;
      if (res['success'] == true) {
        ScaffoldMessenger.of(context).showSnackBar(
          const SnackBar(content: Text('🎉 Pin published to Pinterest!')),
        );
        Navigator.of(context).pop(true);
      } else {
        setState(() => _error = res['error']?.toString() ?? 'Publish failed');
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
    final imgUrl = (_generated?['image_url'] as String?) ?? '';
    final imgB64 = (_generated?['image_b64'] as String?) ?? '';

    return Scaffold(
      appBar: AppBar(title: const Text('Create Pin')),
      body: ListView(
        padding: const EdgeInsets.all(16),
        children: [
          if (_error != null)
            Container(
              padding: const EdgeInsets.all(12),
              margin: const EdgeInsets.only(bottom: 16),
              decoration: BoxDecoration(
                color: const Color(0xFFE60023).withValues(alpha: 0.15),
                borderRadius: BorderRadius.circular(10),
              ),
              child: Text(_error!, style: const TextStyle(color: Color(0xFFFF8888))),
            ),
          TextField(
            controller: _topicCtrl,
            decoration: const InputDecoration(
              labelText: 'Topic (e.g. smartwatch, earbuds, home decor)',
              prefixIcon: Icon(Icons.search),
            ),
          ),
          const SizedBox(height: 14),
          SegmentedButton<bool>(
            segments: const [
              ButtonSegment(value: true, label: Text('With Link (Amazon)'), icon: Icon(Icons.link)),
              ButtonSegment(value: false, label: Text('Without Link (AI)'), icon: Icon(Icons.auto_awesome)),
            ],
            selected: {_withLink},
            onSelectionChanged: (s) => setState(() {
              _withLink = s.first;
              _generated = null;
            }),
          ),
          if (!_withLink) ...[
            const SizedBox(height: 14),
            TextField(
              controller: _descCtrl,
              maxLines: 3,
              decoration: const InputDecoration(
                labelText: 'Describe what it should have or look like',
                alignLabelWithHint: true,
              ),
            ),
          ],
          const SizedBox(height: 16),
          FilledButton.icon(
            onPressed: _loading ? null : _generate,
            style: FilledButton.styleFrom(
              backgroundColor: const Color(0xFFE60023),
              padding: const EdgeInsets.symmetric(vertical: 14),
            ),
            icon: _loading
                ? const SizedBox(
                    height: 18,
                    width: 18,
                    child: CircularProgressIndicator(strokeWidth: 2, color: Colors.white),
                  )
                : Icon(_withLink ? Icons.shopping_bag_outlined : Icons.auto_awesome),
            label: Text(_withLink ? 'Find Product & Generate Copy' : 'Generate AI Pin'),
          ),
          if (_generated != null) ...[
            const SizedBox(height: 24),
            if (imgB64.isNotEmpty)
              ClipRRect(
                borderRadius: BorderRadius.circular(12),
                child: Image.memory(base64Decode(imgB64), height: 220, fit: BoxFit.cover),
              )
            else if (imgUrl.isNotEmpty)
              ClipRRect(
                borderRadius: BorderRadius.circular(12),
                child: Image.network(imgUrl, height: 220, fit: BoxFit.cover),
              ),
            const SizedBox(height: 14),
            Text(
              _generated!['pin_title'] ?? _generated!['title'] ?? '',
              style: const TextStyle(fontSize: 16, fontWeight: FontWeight.w700),
            ),
            const SizedBox(height: 6),
            Text(
              _generated!['pin_description'] ?? '',
              style: const TextStyle(fontSize: 13, color: Color(0xFF8B90A8)),
            ),
            const SizedBox(height: 16),
            DropdownButtonFormField<String>(
              initialValue: _selectedBoard,
              decoration: const InputDecoration(labelText: 'Pinterest Board'),
              items: _boards
                  .map((b) => DropdownMenuItem(value: b, child: Text(b)))
                  .toList(),
              onChanged: (v) => setState(() => _selectedBoard = v),
            ),
            if (_withLink) ...[
              const SizedBox(height: 14),
              TextField(
                controller: _linkCtrl,
                decoration: const InputDecoration(
                  labelText: 'Affiliate Link (https://amzn.to/...)',
                  prefixIcon: Icon(Icons.link),
                ),
              ),
            ],
            const SizedBox(height: 20),
            FilledButton.icon(
              onPressed: _loading ? null : _publish,
              style: FilledButton.styleFrom(
                backgroundColor: const Color(0xFF22C55E),
                padding: const EdgeInsets.symmetric(vertical: 14),
              ),
              icon: const Icon(Icons.publish),
              label: const Text('Publish to Pinterest', style: TextStyle(fontWeight: FontWeight.w700)),
            ),
          ],
        ],
      ),
    );
  }
}
