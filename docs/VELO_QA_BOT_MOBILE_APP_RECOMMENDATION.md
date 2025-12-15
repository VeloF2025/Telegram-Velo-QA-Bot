# IT Management Advisory Document

## Velo QA Bot Mobile Application Conversion

**Document Type:** Technical Recommendation
**Prepared For:** IT Management
**Date:** December 2025
**Classification:** Internal
**Version:** 1.0

---

## Executive Summary

Field technicians currently cannot access the Velo QA Bot due to restrictions on Telegram usage. This document recommends converting the existing Telegram-based photo verification system into native mobile applications for Android and iOS.

**Key Finding:** The existing backend APIs are fully functional and can be reused. Only a mobile frontend needs to be developed, significantly reducing implementation complexity and cost.

**Recommendation:** Implement a Flutter-based cross-platform mobile application with offline capability and native camera/GPS integration.

**Estimated Timeline:** 4-6 weeks
**Estimated Cost:** R150,000 - R250,000 (development) + R2,000/year (app store fees)

---

## 1. Problem Statement

### Current Situation
- The Velo QA Bot operates via Telegram, requiring technicians to have Telegram installed and configured
- Many field technicians cannot access Telegram due to:
  - Corporate device restrictions
  - Personal preference/unfamiliarity with Telegram
  - Network restrictions on Telegram in certain areas
  - Data usage concerns

### Business Impact
- Reduced adoption of the QA verification system
- Inconsistent photo documentation quality
- Manual workarounds that bypass quality controls
- Delayed project completions due to photo verification bottlenecks

### Desired Outcome
- Native mobile apps that technicians can download from official app stores
- Same 11-step verification workflow currently provided by the Telegram bot
- Offline capability for areas with poor connectivity
- Seamless integration with existing backend systems

---

## 2. Current System Architecture

### Existing Components (Fully Operational)

| Component | Status | Purpose |
|-----------|--------|---------|
| DR Photo API | Active (Port 8001) | Photo evaluation and QA scoring |
| Drop Validation API | Active (Port 8090) | DR number validation |
| AI Vision Pipeline | Active | Gemini/OpenAI/Claude for photo analysis |
| PostgreSQL Database | Active | Session and photo metadata storage |
| SharePoint Integration | Active | Photo storage and organization |

### Current Workflow (11 Steps)
1. DR Number Entry
2. Trench Photo
3. Conduit in Trench Photo
4. Warning Tape Photo
5. Backfill Photo
6. Surface Box Photo
7. Lid Placement Photo
8. Duct Entry Photo
9. Splice Photo
10. Coiling Photo
11. GPS Coordinates Capture

### Key Technical Details
- Each step has specific validation rules (photo count, required elements)
- AI evaluates photos with confidence scores
- Minimum thresholds: Pass (80%), Warning (50%), Fail (<50%)
- GPS coordinates verified against project boundaries

---

## 3. Recommended Solution: Flutter Mobile Application

### Why Flutter?

| Factor | Flutter | React Native | PWA |
|--------|---------|--------------|-----|
| Single Codebase | Yes | Yes | Yes |
| Native Performance | Excellent | Good | Limited |
| Camera Integration | Excellent | Good | Limited on iOS |
| GPS Accuracy | Native | Native | Web-based |
| Offline Support | Excellent | Good | Moderate |
| App Store Presence | Yes | Yes | No |
| Development Speed | Fast | Fast | Fastest |
| Long-term Maintenance | Low | Moderate | Low |

### Architecture Overview

```
┌─────────────────────────────────────────────────────────┐
│                  MOBILE APPLICATION                      │
│                    (Flutter/Dart)                        │
│                                                          │
│  ┌──────────┐  ┌──────────┐  ┌──────────┐              │
│  │  Camera  │  │   GPS    │  │ Offline  │              │
│  │  Module  │  │  Module  │  │  Storage │              │
│  └────┬─────┘  └────┬─────┘  └────┬─────┘              │
│       │             │             │                     │
│       └─────────────┼─────────────┘                     │
│                     │                                    │
│              ┌──────▼──────┐                            │
│              │   API Layer  │                            │
│              │   (HTTP/Dio) │                            │
│              └──────┬───────┘                            │
└─────────────────────┼───────────────────────────────────┘
                      │
                      │ HTTPS
                      │
┌─────────────────────▼───────────────────────────────────┐
│              EXISTING BACKEND (No Changes)               │
│                                                          │
│  ┌────────────────┐    ┌────────────────┐              │
│  │  DR Photo API  │    │ Validation API │              │
│  │   (Port 8001)  │    │  (Port 8090)   │              │
│  └───────┬────────┘    └───────┬────────┘              │
│          │                     │                        │
│          └──────────┬──────────┘                        │
│                     │                                    │
│          ┌──────────▼──────────┐                        │
│          │   AI Vision Pipeline │                        │
│          │ (Gemini/OpenAI/Claude)│                       │
│          └──────────┬───────────┘                        │
│                     │                                    │
│          ┌──────────▼──────────┐                        │
│          │     PostgreSQL      │                        │
│          │   + SharePoint      │                        │
│          └─────────────────────┘                        │
└──────────────────────────────────────────────────────────┘
```

### Key Features to Implement

1. **User Authentication**
   - Simple PIN or biometric login
   - Link to technician ID in existing system

2. **11-Step Photo Workflow**
   - Guided step-by-step interface
   - Visual examples of acceptable photos
   - Real-time AI feedback on photo quality

3. **Camera Integration**
   - Native camera access with flash control
   - Image compression for data efficiency
   - EXIF metadata preservation (timestamp, GPS)

4. **GPS Verification**
   - Automatic location capture
   - Visual map showing capture location vs expected zone
   - Accuracy indicator

5. **Offline Capability**
   - Queue photos locally when offline
   - Automatic sync when connectivity restored
   - Local storage using SQLite/Hive

6. **Progress Tracking**
   - Dashboard showing completed/pending steps
   - Session history
   - Photo review capability

---

## 4. Implementation Options

### Option A: Full Flutter Development (Recommended)

**Timeline:** 4-6 weeks
**Cost:** R150,000 - R250,000

**Deliverables:**
- Native Android app (Google Play Store)
- Native iOS app (Apple App Store)
- Full offline capability
- Push notifications for QA results
- Biometric authentication

**Pros:**
- Professional app store presence
- Best user experience
- Full device integration
- Offline reliability

**Cons:**
- Higher initial investment
- Requires app store submissions (1-2 week review process)

### Option B: Progressive Web App (PWA)

**Timeline:** 1-2 weeks
**Cost:** R50,000 - R80,000

**Deliverables:**
- Web application installable as app
- Works on any device with browser
- Basic offline support

**Pros:**
- Fastest to deploy
- No app store approval needed
- Single codebase
- Easy updates

**Cons:**
- iOS camera limitations
- Cannot access GPS in background
- Less professional appearance
- Limited offline capabilities

### Option C: Hybrid Approach

**Timeline:** 2-3 weeks (PWA) + 4-6 weeks (Native)
**Cost:** R200,000 - R300,000 total

**Approach:**
1. Deploy PWA immediately for urgent needs
2. Develop Flutter app in parallel
3. Migrate users to native app when ready

**Pros:**
- Immediate partial solution
- Native app for long-term

**Cons:**
- Higher total cost
- Dual maintenance temporarily

---

## 5. Resource Requirements

### Development Team

| Role | Duration | Source |
|------|----------|--------|
| Flutter Developer | 4-6 weeks | External contractor or internal |
| UI/UX Designer | 1-2 weeks | Can use existing templates |
| QA Tester | 2 weeks | Internal |
| Project Manager | Ongoing | Internal |

### Infrastructure (Minimal Additional)

| Item | Cost | Notes |
|------|------|-------|
| Apple Developer Account | $99/year (~R2,000) | Required for iOS |
| Google Play Developer | $25 once (~R500) | Required for Android |
| SSL Certificate | Already in place | For API security |
| CDN/Hosting | Already in place | Existing infrastructure |

### Ongoing Maintenance

| Item | Estimated Annual Cost |
|------|----------------------|
| Bug fixes and updates | R30,000 - R50,000 |
| OS compatibility updates | R20,000 - R30,000 |
| Feature enhancements | R50,000 - R100,000 (optional) |

---

## 6. Risk Assessment

### Technical Risks

| Risk | Likelihood | Impact | Mitigation |
|------|------------|--------|------------|
| API changes required | Low | Medium | APIs already tested with Telegram bot |
| iOS camera limitations | Low | Medium | Flutter handles this natively |
| Offline sync conflicts | Medium | Low | Implement proper conflict resolution |
| App store rejection | Low | Medium | Follow guidelines, plan for iterations |

### Operational Risks

| Risk | Likelihood | Impact | Mitigation |
|------|------------|--------|------------|
| User adoption | Medium | High | Training, gradual rollout |
| Device compatibility | Low | Medium | Test on common devices |
| Network reliability | Medium | Low | Robust offline capability |

### Security Considerations

| Requirement | Implementation |
|-------------|----------------|
| Data encryption | HTTPS for all API calls |
| Local storage | Encrypted SQLite/Hive database |
| Authentication | PIN + optional biometric |
| Photo integrity | EXIF metadata, server validation |

---

## 7. Open Source Resources

The following open-source resources can accelerate development:

### Flutter Packages (MIT License)

| Package | Purpose | Downloads |
|---------|---------|-----------|
| `camera` | Native camera access | 1M+ |
| `geolocator` | GPS location | 2M+ |
| `dio` | HTTP client | 5M+ |
| `hive` | Offline storage | 1M+ |
| `image_picker` | Photo selection | 3M+ |
| `connectivity_plus` | Network status | 2M+ |

### Reference Projects

1. **Flutter Inspection App** (GitHub)
   - Similar checklist/photo workflow
   - Offline sync pattern
   - Can be used as starting point

2. **React Native Ignite** (MIT License)
   - Production-ready boilerplate
   - Navigation, state management included

3. **Expo Create Stack** (MIT License)
   - Quick React Native setup
   - Camera and location modules

---

## 8. Implementation Timeline

### Phase 1: Setup (Week 1)
- [ ] Flutter project initialization
- [ ] Development environment setup
- [ ] API documentation review
- [ ] UI/UX design finalization

### Phase 2: Core Development (Weeks 2-4)
- [ ] Authentication module
- [ ] Camera integration
- [ ] GPS module
- [ ] API integration layer
- [ ] 11-step workflow UI

### Phase 3: Offline & Polish (Week 5)
- [ ] Offline storage implementation
- [ ] Sync mechanism
- [ ] Error handling
- [ ] Performance optimization

### Phase 4: Testing & Deployment (Week 6)
- [ ] QA testing on multiple devices
- [ ] User acceptance testing
- [ ] App store submissions
- [ ] Documentation

---

## 9. Recommendation

**Primary Recommendation: Option A - Full Flutter Development**

This option provides the best balance of:
- User experience (native performance)
- Reliability (offline capability)
- Professionalism (app store presence)
- Long-term maintainability (single codebase)

**Rationale:**
1. Field technicians need reliable offline capability
2. Camera and GPS integration must be robust
3. App store presence builds user trust
4. One-time investment with low ongoing costs

**Alternative for Urgent Needs:**
If immediate deployment is critical, consider Option C (Hybrid) - deploy PWA within 2 weeks while Flutter development proceeds in parallel.

---

## 10. Next Steps

If this recommendation is approved:

1. **Week 1:** Finalize requirements and select development resource
2. **Week 2:** Begin Flutter development sprint
3. **Week 4:** Internal testing begins
4. **Week 5:** User acceptance testing
5. **Week 6:** App store submissions
6. **Week 7-8:** Staged rollout to technicians

### Approval Required

| Decision | Approver | Date |
|----------|----------|------|
| Budget approval | [Finance Manager] | |
| Technical approach | [IT Manager] | |
| Development resource | [Project Manager] | |
| Go-live authorization | [Operations Manager] | |

---

## Appendix A: API Integration Example

```dart
// Example: Flutter API integration with existing DR Photo API

class DrPhotoApiClient {
  final String baseUrl = 'https://api.velocity-fibre.co.za';
  final Dio _dio = Dio();

  /// Validate DR number before starting session
  Future<DrValidationResult> validateDrNumber(String drNumber) async {
    final response = await _dio.get(
      '$baseUrl/api/drops/$drNumber/validate'
    );
    return DrValidationResult.fromJson(response.data);
  }

  /// Submit photo for AI evaluation
  Future<PhotoEvaluationResult> submitPhoto({
    required String drNumber,
    required String stepId,
    required File photo,
    required GeoLocation location,
  }) async {
    final formData = FormData.fromMap({
      'dr_number': drNumber,
      'step_id': stepId,
      'photo': await MultipartFile.fromFile(photo.path),
      'latitude': location.latitude,
      'longitude': location.longitude,
      'timestamp': DateTime.now().toIso8601String(),
    });

    final response = await _dio.post(
      '$baseUrl/api/dr-photos/evaluate',
      data: formData,
    );

    return PhotoEvaluationResult.fromJson(response.data);
  }
}
```

---

## Appendix B: Glossary

| Term | Definition |
|------|------------|
| DR | Drop Reference - unique identifier for installation point |
| QA | Quality Assurance |
| PWA | Progressive Web App - web app installable on devices |
| Flutter | Google's cross-platform mobile development framework |
| API | Application Programming Interface |
| GPS | Global Positioning System |
| EXIF | Exchangeable Image File Format (photo metadata) |

---

## Document Control

| Version | Date | Author | Changes |
|---------|------|--------|---------|
| 1.0 | Dec 2025 | AI Systems Team | Initial document |

---

**Prepared by:** BOSS AI Systems
**Contact:** [IT Support Contact]
**Review Date:** [Quarterly Review Date]
