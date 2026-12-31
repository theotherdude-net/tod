import Foundation
import FoundationModels

@main struct Recovery {
    static func main() async throws {
        let session = LanguageModelSession()
        let response = try await session.respond(
            to: String(decoding: FileHandle.standardInput.readDataToEndOfFile(), as: UTF8.self),
            options: GenerationOptions(sampling: .greedy)
        )
        print(response.content)
    }
}
