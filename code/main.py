import os
from dotenv import load_dotenv
from neo4j import GraphDatabase
from seoul_bus import SeoulBus
from gyeonggi_bus import GyeonggiBus
from metro import Metro 
from transfer import create_transfer_edges

load_dotenv()

class GraphApp:
    def __init__(self, uri, user, password):
        self.driver = GraphDatabase.driver(uri, auth=(user, password))

    def close(self):
        self.driver.close()

    def create_constraints(self):
        """멀티레이어 모델에 최적화된 고유 제약 조건 및 탐색 속도 향상용 인덱스를 설정합니다."""
        with self.driver.session() as session:
            # 1. 모든 정류소/역(마스터 및 가상 플랫폼 전체)은 node_id가 고유해야 함
            try:
                session.run("CREATE CONSTRAINT FOR (s:Station) REQUIRE s.node_id IS UNIQUE")
                print("- Station node_id 고유 제약 조건 설정 완료")
            except Exception:
                print("- Station 고유 제약 조건이 이미 존재하거나 건너뜁니다.")

            # 2. 모든 노선(버스 노선 및 지하철 호선)은 route_id가 고유해야 함
            try:
                session.run("CREATE CONSTRAINT FOR (r:Route) REQUIRE r.route_id IS UNIQUE")
                print("- Route route_id 고유 제약 조건 설정 완료")
            except Exception:
                print("- Route 고유 제약 조건이 이미 존재하거나 건너뜁니다.")

            # 3. NEXT_STOP 관계의 route_id 속성에 인덱스 생성 (주행선 고속 스캔용)
            try:
                session.run("CREATE INDEX next_stop_route_id_idx FOR ()-[r:NEXT_STOP]-() ON (r.route_id)")
                print("- NEXT_STOP 관계(route_id) 인덱스 설정 완료")
            except Exception:
                print("- NEXT_STOP 관계 인덱스가 이미 존재하거나 건너뜁니다.")

            # 4. ⭐️ [신설] Station의 is_master 속성 인덱스 추가 (GDS 및 환승망 구축 속도 극대화)
            try:
                session.run("CREATE INDEX station_is_master_idx FOR (s:Station) ON (s.is_master)")
                print("- Station(is_master) 속성 인덱스 설정 완료")
            except Exception:
                print("- Station(is_master) 인덱스가 이미 존재하거나 건너뜁니다.")

            # 5. ⭐️ [신설] BOARD 및 ALIGHT 관계의 고속 매칭을 위한 릴레이션 인덱스 추가
            try:
                session.run("CREATE INDEX board_relation_idx FOR ()-[r:BOARD]-() ON (r.type)")
                session.run("CREATE INDEX alight_relation_idx FOR ()-[r:ALIGHT]-() ON (r.type)")
                print("- BOARD / ALIGHT 관계 인덱스 설정 완료")
            except Exception:
                print("- BOARD / ALIGHT 관계 인덱스가 이미 존재하거나 건너뜁니다.")


if __name__ == "__main__":
    app = GraphApp(
        os.getenv("NEO4J_URI"), 
        os.getenv("NEO4J_USERNAME"), 
        os.getenv("NEO4J_PASSWORD")
    )
    
    try:
        # 0. 성능 최적화를 위한 DB 제약조건 및 관계 인덱스 활성화
        print("0단계: 데이터베이스 제약 조건 및 고속 인덱스 생성 중...")
        app.create_constraints()
        
        # 1. 서울 버스 데이터 적재 (마스터 노드 생성 -> 플랫폼 노드 분화 -> BOARD/ALIGHT/NEXT_STOP 구축)
        print("\n1단계: 서울 시내버스 네트워크 적재 시작...")
        seoul_bus_manager = SeoulBus(app)
        seoul_bus_manager.generate_seoul_busstops()
        seoul_bus_manager.generate_seoul_buses()
        seoul_bus_manager.generate_seoul_bus_rels()
        
        # 2. 경기 버스 데이터 적재 (서울 버스 레이어 모델과 100% 호환 구조로 연동 적재)
        print("\n2단계: 경기도 광역/시내버스 네트워크 적재 시작...")
        gyeonggi_bus_manager = GyeonggiBus(app)
        gyeonggi_bus_manager.generate_gyeonggi_busstops()
        gyeonggi_bus_manager.generate_gyeonggi_buses()
        gyeonggi_bus_manager.generate_gyeonggi_bus_rels()
        
        # 3. 수도권 지하철 노선도 데이터 적재 (가상 플랫폼 ID: '코드_호선명' 포맷팅 적용)
        print("\n3단계: 수도권 광역철도(지하철) 네트워크 적재 시작...")
        metro_manager = Metro(app)
        metro_manager.load_metro_data(
            "../data/data-metro-line-1.0.0.json", 
            "../data/서울교통공사_지하철 호선별 첫차와 막차 정보(전철역코드,외부코드).csv"
        )
        
        # 4. 물리 마스터 노드 간의 도보 환승 데이터 로드 프로세스 실행
        print("\n4단계: 물리 거점(is_master=true) 간 반경 1000m 도보 환승 네트워크 생성 중...")
        create_transfer_edges(app)
        
        print("\n[🎉 대성공] 멀티레이어 대기 비용 모델 기반의 수도권 광역 대중교통망 통합 DB 구축이 완료되었습니다!")

    except Exception as main_error:
        print("\n❌ 데이터 통합 적재 중 치명적인 에러 발생:")
        print(main_error)

    finally:
        app.close()