// Batch OCR using the macOS Vision framework.
//
// Usage:  swift ocr_mac.swift <list-file>
//         swiftc -O ocr_mac.swift -o ocr_mac && ./ocr_mac <list-file>
//
// <list-file> holds one image path per line. One JSON object per image is
// written to stdout, one per line:
//
//   {"path":"...","ok":true,"lines":[{"t":"...","c":0.93,"y":0.12,"x":0.08}]}
//
// Everything else (progress, failures) goes to stderr so stdout stays parsable.

import Foundation
import Vision
import CoreGraphics
import ImageIO

func loadImage(_ path: String) -> CGImage? {
    let url = URL(fileURLWithPath: path) as CFURL
    guard let src = CGImageSourceCreateWithURL(url, nil) else { return nil }
    return CGImageSourceCreateImageAtIndex(src, 0, nil)
}

func jsonString(_ s: String) -> String {
    let data = try! JSONSerialization.data(withJSONObject: [s], options: [])
    var out = String(data: data, encoding: .utf8)!
    out.removeFirst()          // [
    out.removeLast()           // ]
    return out
}

func recognise(_ cg: CGImage) -> [(String, Float, CGRect)] {
    let request = VNRecognizeTextRequest()
    request.recognitionLevel = .accurate
    request.usesLanguageCorrection = true
    request.recognitionLanguages = ["en-GB", "en-US"]
    if #available(macOS 13.0, *) {
        request.automaticallyDetectsLanguage = true
    }
    let handler = VNImageRequestHandler(cgImage: cg, orientation: .up, options: [:])
    do {
        try handler.perform([request])
    } catch {
        FileHandle.standardError.write("ocr failed: \(error)\n".data(using: .utf8)!)
        return []
    }
    guard let results = request.results else { return [] }
    return results.compactMap { obs in
        guard let top = obs.topCandidates(1).first else { return nil }
        return (top.string, top.confidence, obs.boundingBox)
    }
}

let args = CommandLine.arguments
guard args.count > 1, let listing = try? String(contentsOfFile: args[1], encoding: .utf8) else {
    FileHandle.standardError.write("usage: ocr_mac <list-file>\n".data(using: .utf8)!)
    exit(2)
}

let paths = listing.split(separator: "\n").map(String.init).filter { !$0.isEmpty }

for path in paths {
    guard let cg = loadImage(path) else {
        print("{\"path\":\(jsonString(path)),\"ok\":false,\"lines\":[]}")
        continue
    }
    let lines = recognise(cg)
    // Vision's origin is bottom-left; flip y so 0 is the top of the page,
    // which is the order a reader expects.
    let sorted = lines.sorted { a, b in
        let ay = 1 - a.2.origin.y - a.2.height
        let by = 1 - b.2.origin.y - b.2.height
        if abs(ay - by) > 0.012 { return ay < by }
        return a.2.origin.x < b.2.origin.x
    }
    let body = sorted.map { (t, c, r) -> String in
        let y = 1 - r.origin.y - r.height
        return "{\"t\":\(jsonString(t)),\"c\":\(String(format: "%.3f", c))," +
               "\"y\":\(String(format: "%.4f", y)),\"x\":\(String(format: "%.4f", r.origin.x))," +
               "\"w\":\(String(format: "%.4f", r.width)),\"h\":\(String(format: "%.4f", r.height))}"
    }.joined(separator: ",")
    print("{\"path\":\(jsonString(path)),\"ok\":true,\"lines\":[\(body)]}")
    fflush(stdout)
}
