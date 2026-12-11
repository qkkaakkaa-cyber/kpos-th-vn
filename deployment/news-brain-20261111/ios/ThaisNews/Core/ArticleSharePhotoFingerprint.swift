import CoreGraphics

/// Compare the visible pixels of photos that may have been resized or re-encoded.
struct ArticleSharePhotoFingerprint {
    private static let side = 32
    private let aspectRatio: Double
    private let pixels: [UInt8]

    init?(_ image: CGImage) {
        let side = Self.side
        var pixels = [UInt8](repeating: 0, count: side * side * 4)
        let didDraw = pixels.withUnsafeMutableBytes { buffer -> Bool in
            let format = CGBitmapInfo.byteOrder32Big.rawValue | CGImageAlphaInfo.noneSkipLast.rawValue
            guard let colorSpace = CGColorSpace(name: CGColorSpace.sRGB),
                  let context = CGContext(data: buffer.baseAddress, width: side, height: side,
                                          bitsPerComponent: 8, bytesPerRow: side * 4,
                                          space: colorSpace, bitmapInfo: format) else { return false }
            let bounds = CGRect(x: 0, y: 0, width: side, height: side)
            context.setFillColor(CGColor(gray: 1, alpha: 1))
            context.fill(bounds)
            context.interpolationQuality = .medium
            context.draw(image, in: bounds)
            return true
        }
        guard didDraw else { return nil }
        self.aspectRatio = Double(image.width) / Double(image.height)
        self.pixels = pixels
    }

    func matches(_ other: Self) -> Bool {
        // Keep intentional changes in crop, framing and individual subject details.
        guard min(aspectRatio, other.aspectRatio) >= max(aspectRatio, other.aspectRatio) * 0.97 else {
            return false
        }
        var totalDifference = 0
        var stronglyChanged = 0
        for pixel in stride(from: 0, to: pixels.count, by: 4) {
            for channel in pixel..<(pixel + 3) {
                let difference = abs(Int(pixels[channel]) - Int(other.pixels[channel]))
                totalDifference += difference
                if difference > 24 { stronglyChanged += 1 }
            }
        }
        let channels = Self.side * Self.side * 3
        return totalDifference <= channels * 4 && stronglyChanged * 20 <= channels
    }
}
