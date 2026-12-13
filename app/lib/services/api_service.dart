import 'dart:convert';
import 'package:http/http.dart' as http;
import 'package:shared_preferences/shared_preferences.dart';
import '../config.dart';

class ApiService {
  static const _tokenKey = 'pinorbit_auth_token';

  static Future<String?> getToken() async {
    final prefs = await SharedPreferences.getInstance();
    return prefs.getString(_tokenKey);
  }

  static Future<void> saveToken(String token) async {
    final prefs = await SharedPreferences.getInstance();
    await prefs.setString(_tokenKey, token);
  }

  static Future<void> logout() async {
    final prefs = await SharedPreferences.getInstance();
    await prefs.remove(_tokenKey);
  }

  static Future<Map<String, dynamic>> login(String username, String password) async {
    final resp = await http.post(
      Uri.parse('${AppConfig.baseUrl}/api/mobile/login/'),
      headers: {'Content-Type': 'application/json'},
      body: jsonEncode({'username': username, 'password': password}),
    );
    final data = jsonDecode(resp.body) as Map<String, dynamic>;
    if (resp.statusCode == 200 && data['token'] != null) {
      await saveToken(data['token'] as String);
      return data;
    }
    throw Exception(data['error'] ?? 'Login failed (${resp.statusCode})');
  }

  static Future<Map<String, dynamic>> register(
      String username, String email, String password) async {
    final resp = await http.post(
      Uri.parse('${AppConfig.baseUrl}/api/mobile/register/'),
      headers: {'Content-Type': 'application/json'},
      body: jsonEncode({
        'username': username,
        'email': email,
        'password': password,
      }),
    );
    final data = jsonDecode(resp.body) as Map<String, dynamic>;
    if (resp.statusCode == 200 && data['token'] != null) {
      await saveToken(data['token'] as String);
      return data;
    }
    throw Exception(data['error'] ?? 'Registration failed (${resp.statusCode})');
  }

  static Future<Map<String, dynamic>> getDashboard() async {
    final token = await getToken();
    if (token == null) throw Exception('Not logged in');
    final resp = await http.get(
      Uri.parse('${AppConfig.baseUrl}/api/mobile/dashboard/'),
      headers: {'Authorization': 'Bearer $token'},
    );
    if (resp.statusCode == 401) {
      await logout();
      throw Exception('Session expired');
    }
    final data = jsonDecode(resp.body) as Map<String, dynamic>;
    if (resp.statusCode == 200) return data;
    throw Exception(data['error'] ?? 'Failed to load dashboard');
  }

  static Future<List<String>> getBoards() async {
    final token = await getToken();
    if (token == null) throw Exception('Not logged in');
    final resp = await http.get(
      Uri.parse('${AppConfig.baseUrl}/api/mobile/boards/'),
      headers: {'Authorization': 'Bearer $token'},
    );
    final data = jsonDecode(resp.body) as Map<String, dynamic>;
    if (resp.statusCode == 200) {
      return List<String>.from(data['boards'] ?? []);
    }
    throw Exception(data['error'] ?? 'Failed to load boards');
  }

  static Future<Map<String, dynamic>> searchProduct(String topic) async {
    final token = await getToken();
    if (token == null) throw Exception('Not logged in');
    final resp = await http.post(
      Uri.parse('${AppConfig.baseUrl}/api/mobile/search-product/'),
      headers: {
        'Authorization': 'Bearer $token',
        'Content-Type': 'application/json',
      },
      body: jsonEncode({'topic': topic}),
    );
    final data = jsonDecode(resp.body) as Map<String, dynamic>;
    if (resp.statusCode == 200) return data;
    throw Exception(data['error'] ?? 'Product search failed');
  }

  static Future<Map<String, dynamic>> generateAiPin(
      String topic, String description) async {
    final token = await getToken();
    if (token == null) throw Exception('Not logged in');
    final resp = await http.post(
      Uri.parse('${AppConfig.baseUrl}/api/mobile/generate-ai-pin/'),
      headers: {
        'Authorization': 'Bearer $token',
        'Content-Type': 'application/json',
      },
      body: jsonEncode({'topic': topic, 'description': description}),
    );
    final data = jsonDecode(resp.body) as Map<String, dynamic>;
    if (resp.statusCode == 200) return data;
    throw Exception(data['error'] ?? 'AI pin generation failed');
  }

  static Future<Map<String, dynamic>> publishPin({
    required String title,
    required String description,
    required String altText,
    required String boardName,
    required String link,
    required String imageUrl,
    required String imageB64,
    required String asin,
    required String topic,
    required String pinType,
  }) async {
    final token = await getToken();
    if (token == null) throw Exception('Not logged in');
    final resp = await http.post(
      Uri.parse('${AppConfig.baseUrl}/api/mobile/publish-pin/'),
      headers: {
        'Authorization': 'Bearer $token',
        'Content-Type': 'application/json',
      },
      body: jsonEncode({
        'title': title,
        'description': description,
        'alt_text': altText,
        'board_name': boardName,
        'link': link,
        'image_url': imageUrl,
        'image_b64': imageB64,
        'asin': asin,
        'topic': topic,
        'pin_type': pinType,
      }),
    );
    final data = jsonDecode(resp.body) as Map<String, dynamic>;
    if (resp.statusCode == 200) return data;
    throw Exception(data['error'] ?? 'Publish failed');
  }

  static Future<Map<String, dynamic>> getSettings() async {
    final token = await getToken();
    if (token == null) throw Exception('Not logged in');
    final resp = await http.get(
      Uri.parse('${AppConfig.baseUrl}/api/mobile/settings/'),
      headers: {'Authorization': 'Bearer $token'},
    );
    final data = jsonDecode(resp.body) as Map<String, dynamic>;
    if (resp.statusCode == 200) return data;
    throw Exception(data['error'] ?? 'Failed to load settings');
  }

  static Future<void> saveSettings(Map<String, dynamic> payload) async {
    final token = await getToken();
    if (token == null) throw Exception('Not logged in');
    final resp = await http.post(
      Uri.parse('${AppConfig.baseUrl}/api/mobile/settings/'),
      headers: {
        'Authorization': 'Bearer $token',
        'Content-Type': 'application/json',
      },
      body: jsonEncode(payload),
    );
    if (resp.statusCode != 200) {
      final data = jsonDecode(resp.body) as Map<String, dynamic>;
      throw Exception(data['error'] ?? 'Failed to save settings');
    }
  }
}
