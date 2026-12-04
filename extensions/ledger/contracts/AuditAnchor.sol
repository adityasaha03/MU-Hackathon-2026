// SPDX-License-Identifier: MIT
pragma solidity ^0.8.24;

/// @title AuditAnchor — Append-only cryptographic audit batch anchoring (E05-C)
contract AuditAnchor {
    struct BatchRecord {
        uint32 schemaVersion;
        uint64 firstSeq;
        uint64 lastSeq;
        bytes32 previousBatchDigest;
        bytes32 batchDigest;
        uint256 anchoredAt;
        bool exists;
    }

    mapping(bytes32 => BatchRecord) private batches;

    event BatchAnchored(
        bytes32 indexed batchId,
        uint32 schemaVersion,
        uint64 firstSeq,
        uint64 lastSeq,
        bytes32 previousBatchDigest,
        bytes32 batchDigest
    );

    function anchorBatch(
        bytes32 batchId,
        uint32 schemaVersion,
        uint64 firstSeq,
        uint64 lastSeq,
        bytes32 previousBatchDigest,
        bytes32 batchDigest
    ) external {
        require(batchId != bytes32(0), "batchId required");
        require(schemaVersion > 0, "schemaVersion > 0");
        require(firstSeq > 0 && lastSeq >= firstSeq, "invalid seq range");
        require(batchDigest != bytes32(0), "batchDigest required");
        require(!batches[batchId].exists, "batch already anchored");

        batches[batchId] = BatchRecord({
            schemaVersion: schemaVersion,
            firstSeq: firstSeq,
            lastSeq: lastSeq,
            previousBatchDigest: previousBatchDigest,
            batchDigest: batchDigest,
            anchoredAt: block.timestamp,
            exists: true
        });

        emit BatchAnchored(
            batchId,
            schemaVersion,
            firstSeq,
            lastSeq,
            previousBatchDigest,
            batchDigest
        );
    }

    function getBatch(bytes32 batchId)
        external
        view
        returns (
            uint32 schemaVersion,
            uint64 firstSeq,
            uint64 lastSeq,
            bytes32 previousBatchDigest,
            bytes32 batchDigest,
            uint256 anchoredAt,
            bool exists
        )
    {
        BatchRecord memory r = batches[batchId];
        return (
            r.schemaVersion,
            r.firstSeq,
            r.lastSeq,
            r.previousBatchDigest,
            r.batchDigest,
            r.anchoredAt,
            r.exists
        );
    }
}
