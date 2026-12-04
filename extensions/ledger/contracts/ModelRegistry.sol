// SPDX-License-Identifier: MIT
pragma solidity ^0.8.24;

/// @title ModelRegistry — Append-only frozen E03/E04 model digest registry (E05-D)
/// @notice familyCode: 1=FL, 2=RL
contract ModelRegistry {
    struct ModelEntry {
        uint8 familyCode;
        uint32 version;
        bytes32 artifactDigest;
        bytes32 metricsDigest;
        bytes32 promotionReceiptId;
        uint256 registeredAt;
        bool exists;
    }

    mapping(bytes32 => ModelEntry) private models;

    event ModelRegistered(
        bytes32 indexed modelId,
        uint8 indexed familyCode,
        uint32 version,
        bytes32 artifactDigest,
        bytes32 metricsDigest,
        bytes32 promotionReceiptId
    );

    function registerModel(
        bytes32 modelId,
        uint8 familyCode,
        uint32 version,
        bytes32 artifactDigest,
        bytes32 metricsDigest,
        bytes32 promotionReceiptId
    ) external {
        require(modelId != bytes32(0), "modelId required");
        require(familyCode == 1 || familyCode == 2, "familyCode must be 1 or 2");
        require(version > 0, "version > 0");
        require(artifactDigest != bytes32(0), "artifactDigest required");
        require(metricsDigest != bytes32(0), "metricsDigest required");
        require(promotionReceiptId != bytes32(0), "promotionReceiptId required");
        require(!models[modelId].exists, "model already registered");

        models[modelId] = ModelEntry({
            familyCode: familyCode,
            version: version,
            artifactDigest: artifactDigest,
            metricsDigest: metricsDigest,
            promotionReceiptId: promotionReceiptId,
            registeredAt: block.timestamp,
            exists: true
        });

        emit ModelRegistered(
            modelId,
            familyCode,
            version,
            artifactDigest,
            metricsDigest,
            promotionReceiptId
        );
    }

    function getModel(bytes32 modelId)
        external
        view
        returns (
            uint8 familyCode,
            uint32 version,
            bytes32 artifactDigest,
            bytes32 metricsDigest,
            bytes32 promotionReceiptId,
            uint256 registeredAt,
            bool exists
        )
    {
        ModelEntry memory m = models[modelId];
        return (
            m.familyCode,
            m.version,
            m.artifactDigest,
            m.metricsDigest,
            m.promotionReceiptId,
            m.registeredAt,
            m.exists
        );
    }
}
